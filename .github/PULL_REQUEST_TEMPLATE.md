## What changed and why

<!-- Link the issue if there is one: Fixes #123 -->

## How it was tested

<!-- Say what you tried, with which SDR hardware, mode and decoder (for rpi/: which Pi and OS), and the result of the unit tests. -->

## Changelog

<!-- The text for CHANGELOG.md and installer/INSTALL.txt. The maintainer copies it there after the merge: do not edit those files. -->

## Checklist

- [ ] One topic only
- [ ] `README.md` and `API/API.md` updated if behaviour or the HTTP API changed
- [ ] Change log text written above, `CHANGELOG.md` and `installer/INSTALL.txt` not edited
- [ ] `.venv\Scripts\python -m unittest discover -s tests` passes; new tests are `unittest.TestCase`, not pytest
- [ ] Version number not changed
- [ ] Nothing from my own station committed (data, logs, recordings, dongle serial numbers)
- [ ] New third-party components added to `NOTICE.md`
- [ ] If transmit code or TX limits changed: discussed in an issue first, tested into a dummy load
