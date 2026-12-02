"""PSU-wide advisory locking and ownership for GUI HV operations.

The lock path is shared with LVHVBox/Client/ramp-hv.py. IO is injected into
HVOperation so its lifecycle can be tested without hardware or Tk.
"""
import fcntl
import os
import select
import subprocess
import threading
import time
from psu_ssh import ssh_command,configured_psu

LOCK_PATH = '/tmp/ramp-hv.lock'


class RampBusy(RuntimeError):
    pass


class OperationStopped(RuntimeError):
    pass


def _close_process(process):
    if process.stdin is not None:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if process.stdout is not None:
        process.stdout.close()


class RampLock:
    def __init__(self, file=None, process=None):
        self.file = file
        self.process = process

    def alive(self):
        if self.file is not None:
            return not self.file.closed
        return self.process is not None and self.process.poll() is None

    def close(self):
        if self.file is not None:
            self.file.close()
            self.file = None
        if self.process is not None:
            _close_process(self.process)
            self.process = None


def acquire_ramp_lock(host, timeout=10, transport=None):
    """Lock on the actual PSU, never the localhost tunnel endpoint."""
    if transport is None and host in ('localhost', '127.0.0.1'):
        lock_file = open(LOCK_PATH, 'a+')
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_file.close()
            raise RampBusy('An HV operation already holds the PSU lock')
        except BaseException:
            lock_file.close()
            raise
        return RampLock(file=lock_file)

    # Use the exact same configured endpoint as the GUI tunnel when supplied.
    # A distinct conflict exit code separates contention from SSH/remote errors.
    options=['-T','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2']
    remote=["flock -n -E 73 /tmp/ramp-hv.lock sh -c 'echo LOCKED; cat >/dev/null'"]
    if transport is None:
        transport=configured_psu(host)
    command=ssh_command(transport,options=options,remote=remote,timeout=timeout)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + timeout + 2
        acknowledgement = b''
        while time.monotonic() < deadline:
            ready, _, _ = select.select([process.stdout], [], [],
                                        max(0, deadline - time.monotonic()))
            if not ready:
                break
            chunk = os.read(process.stdout.fileno(), 128)
            if not chunk:
                break
            acknowledgement += chunk
            if acknowledgement == b'LOCKED\n' and process.poll() is None:
                return RampLock(process=process)
            if b'\n' in acknowledgement or len(acknowledgement) > 128:
                break
        try:
            return_code = process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            return_code = None
        if return_code == 73:
            raise RampBusy('An HV operation already holds the lock on %s' % host)
        raise RuntimeError('Cannot acquire HV lock on %s (SSH error or timeout)' % host)
    except BaseException:
        _close_process(process)
        raise


class HVOperation:
    def __init__(self, host, channels, voltage, down, factory,
                 lock_factory=acquire_ramp_lock):
        self.host = host
        self.channels = tuple(channels)
        self.voltage = voltage
        self.down = down
        self.factory = factory
        self.lock_factory = lock_factory
        self.stopped = threading.Event()
        self.finished = threading.Event()
        self.reason = None
        self._reason_lock = threading.Lock()
        self.lock = None

    def cancel(self, reason='Cancelled'):
        with self._reason_lock:
            if not self.stopped.is_set():
                self.reason = reason
                self.stopped.set()

    def check(self):
        if self.lock is not None and not self.lock.alive():
            self.cancel('PSU lock connection lost')
        if self.stopped.is_set():
            raise OperationStopped(self.reason)

    def _watch_lock(self):
        while not self.finished.wait(0.1):
            if not self.lock.alive():
                self.cancel('PSU lock connection lost')
                return

    def _ramp_channel(self, connection, channel):
        try:
            self.check()
            if connection.QueryTripStatus(channel):
                raise RuntimeError('Channel %d is tripped' % channel)
            self.check()
            result = connection.SetWireVoltage(channel, self.voltage)
            self.check()
            if not isinstance(result, str) or not result.startswith('stop @'):
                raise RuntimeError('Channel %d ramp did not complete: %s' % (channel, result))
        except Exception as error:
            self.cancel(str(error))

    def _preflight_connections(self, connections):
        pass

    def _start_channels(self, connections, workers):
        for connection, channel in connections:
            self.check()
            worker = threading.Thread(target=self._ramp_channel, args=(connection, channel), daemon=True)
            worker.start()
            workers.append(worker)

    def run(self):
        connections = []
        workers = []
        watcher = None
        try:
            self.check()
            self.lock = self.lock_factory(self.host)
            self.check()
            watcher = threading.Thread(target=self._watch_lock, daemon=True)
            watcher.start()
            for channel in self.channels:
                self.check()
                connection = self.factory(self)
                connections.append((connection, channel))
                self.check()
            self._preflight_connections(connections)
            self._start_channels(connections, workers)
            for worker in workers:
                worker.join()
            self.check()
            if self.down:
                for connection, channel in connections:
                    self.check()
                    connection._set_hv_by_dac(channel, 0)
            self.check()
            return 'Complete'
        except Exception as error:
            self.cancel(str(error))
            return self.reason
        finally:
            # Keep ownership until every worker and connection is finished.
            for worker in workers:
                worker.join()
            for connection, _ in connections:
                try:
                    connection.close()
                except Exception:
                    pass
            self.finished.set()
            if watcher is not None:
                watcher.join()
            if self.lock is not None:
                self.lock.close()


class TripResetOperation(HVOperation):
    """Explicit sequential resets under the same PSU lock as HV ramps."""
    def __init__(self, host, channels, factory, guard, lock_factory=acquire_ramp_lock):
        super().__init__(host, channels, 0.0, False, factory, lock_factory)
        self.guard = guard

    def _preflight_connections(self, connections):
        for connection, channel in connections:
            self.check()
            self.guard(connection, channel)
        for connection, channel in connections:
            self.check()
            if connection.QueryTripStatus(channel) not in (1, True):
                raise RuntimeError('Channel %d no longer confirmed tripped; no reset started' % channel)

    def _start_channels(self, connections, workers):
        for connection, channel in connections:
            self.check()
            self.guard(connection, channel)
            if connection.QueryTripStatus(channel) not in (1, True):
                raise RuntimeError('Channel %d trip changed; remaining resets stopped' % channel)
            connection._set_hv_by_dac(channel, 0)
            self.stopped.wait(3.0)
            self.check()
            self.guard(connection, channel)
            if connection.ResetTripStatus(channel) != 1:
                raise RuntimeError('Channel %d reset was not acknowledged; remaining resets stopped' % channel)
            self.check()
            if connection.QueryTripStatus(channel) not in (0, False):
                raise RuntimeError('Channel %d reset sent but trip is not verified clear; remaining resets stopped' % channel)
