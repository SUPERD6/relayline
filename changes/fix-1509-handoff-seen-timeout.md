### Fixed

- Session start no longer marks a handoff as seen when the hook is cut off at its time limit before showing it, for example while another process holds the receipt lock: it is marked only once its text is in the hook's output, so the next start shows it. In the hook, the receipt lock is waited for briefly; when busy, the receipt stays `delivered`. (#1509)
