"""Serialized monitoring recovery; hardware writes are never replayed."""
import struct
import threading
import time


class MonitoringUnavailable(ConnectionError):
    pass


class MonitoringStopped(MonitoringUnavailable):
    pass


class MonitoringRecovery:
    READ_COMMANDS = frozenset(('readMonV48', 'trip_status'))
    TRANSPORT_ERRORS = (OSError, EOFError, ValueError, struct.error)

    def __init__(self, reconnect, disconnect, label, clock=time.monotonic,
                 initial_delay=1.0, max_delay=30.0, log=print):
        self.reconnect = reconnect
        self.disconnect = disconnect
        self.label = label
        self.clock = clock
        self.initial_delay = initial_delay
        self.max_delay = max_delay
        self.delay = initial_delay
        self.retry_at = 0.0
        self.reason = None
        self.state = (True, 0)  # Atomic snapshot for nonblocking Tk callbacks.
        self.stopped = threading.Event()
        self.lock = threading.RLock()
        self.observer_lock = threading.Lock()
        self.observers = []
        self.log = log

    def register(self, mark_unknown):
        # Registration happens on Tk's thread and must not wait behind IO.
        with self.observer_lock:
            self.observers.append(mark_unknown)
            if not self.state[0]:
                mark_unknown()

    def stop(self):
        # Do not wait for a query's lock on the Tk thread during shutdown.
        self.stopped.set()

    def _disconnect(self):
        try:
            self.disconnect()
        except Exception:
            pass

    def _fault(self, error):
        # Closing SSH tunnels can interrupt a read already in progress. Once
        # shutdown starts, release the connection without scheduling recovery.
        if self.stopped.is_set():
            self._disconnect()
            return
        self.state = (False, self.state[1] + 1)
        self.reason = str(error)
        delay = self.delay
        self.retry_at = self.clock() + delay
        self.delay = min(self.max_delay, 2 * self.delay)
        self._disconnect()
        if self.stopped.is_set():
            return
        with self.observer_lock:
            observers = list(self.observers)
        for mark_unknown in observers:
            if self.stopped.is_set():
                return
            mark_unknown()
        if self.stopped.is_set():
            return
        self.log('%s monitoring unavailable: %s; next reconnect in %.0fs' %
                 (self.label, error, delay))

    def execute(self, command, transact):
        with self.lock:
            if self.stopped.is_set():
                raise MonitoringStopped('Monitoring stopped')
            is_read = command in self.READ_COMMANDS
            if not self.state[0]:
                if not is_read:
                    raise MonitoringUnavailable(
                        'Connection unavailable; command not sent or queued. '
                        'Wait for monitoring recovery, then explicitly request the action again.')
                if self.clock() < self.retry_at:
                    raise MonitoringUnavailable('Monitoring reconnect pending: %s' % self.reason)
                try:
                    self.reconnect()
                except Exception as error:
                    self._fault(error)
                    if self.stopped.is_set():
                        raise MonitoringStopped('Monitoring stopped') from error
                    raise MonitoringUnavailable('Monitoring reconnect failed: %s' % error) from error
                if self.stopped.is_set():
                    self._disconnect()
                    raise MonitoringStopped('Monitoring stopped')
                self.state = (True, self.state[1] + 1)
            try:
                # Exactly one attempt. Never re-enter this callback after an error.
                result = transact()
            except self.TRANSPORT_ERRORS as error:
                self._fault(error)
                if is_read and self.stopped.is_set():
                    raise MonitoringStopped('Monitoring stopped') from error
                # Preserve an in-flight write's original error: its delivery
                # may be uncertain even when the GUI is shutting down.
                raise
            if is_read:
                self.delay = self.initial_delay
            return result
