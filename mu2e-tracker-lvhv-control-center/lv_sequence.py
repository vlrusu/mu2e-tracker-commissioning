"""Serialize local LV actions and run cancellable, sequential PSU power commands."""
import threading


class LVActions:
    def __init__(self, interval=1.0):
        self.interval = interval
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.closing = threading.Event()
        self.thread = None

    def run_single(self, callback):
        # Reject overlapping actions; never defer a hardware write for later.
        if not self.lock.acquire(blocking=False):
            raise RuntimeError('Another LV action is running; command not sent')
        try:
            if self.closing.is_set():
                raise RuntimeError('GUI closing; command not sent')
            return callback()
        finally:
            self.lock.release()

    def start(self, connections, enabled, progress, finished):
        targets = sorted(list(connections), key=lambda pair: pair[0]['slot'])
        if self.closing.is_set() or not self.lock.acquire(blocking=False):
            return False
        self.cancelled.clear()
        self.thread = threading.Thread(
            target=self._run, args=(targets, enabled, progress, finished), daemon=True)
        try:
            self.thread.start()
        except Exception:
            self.lock.release()
            raise
        return True

    def cancel(self):
        self.cancelled.set()

    def shutdown(self):
        self.closing.set()
        self.cancel()

    def _run(self, targets, enabled, progress, finished):
        action = 'On' if enabled else 'Off'
        total = len(targets)
        acknowledged = 0
        failures = []
        status = 'complete'
        try:
            for index, (config, connection) in enumerate(targets, 1):
                if self.cancelled.is_set() or self.closing.is_set():
                    status = 'stopped'
                    break
                host = config['host']
                progress('%s %d/%d: Slot %02d (%s)' %
                         (action, index, total, config['slot'], host))
                try:
                    if enabled:
                        result = connection.EnableLowVoltage(6)
                    else:
                        result = connection.DisableLowVoltage(6)
                    if result[0][0] != 0:
                        raise RuntimeError('server returned %s' % (result,))
                    acknowledged += 1
                except Exception as error:
                    failures.append(host)
                    progress('%s failed for %s: %s' % (action, host, error))
                    if enabled:
                        status = 'stopped on error'
                        break
                if index < total and self.cancelled.wait(self.interval):
                    status = 'stopped'
                    break
        except Exception as error:
            status = 'failed: %s' % error
        finally:
            message = 'All %s %s: %d/%d acknowledged' % (
                action, status, acknowledged, total)
            if failures:
                message += '; failed: ' + ', '.join(failures)
            self.lock.release()
            finished(message)
