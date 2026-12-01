# HTTPX MockTransport timeout study

A local probe of how the synchronous and asynchronous HTTPX clients pass timeout settings to `MockTransport` and surface exceptions raised by its in-process handler. It covers default and per-request timeouts, explicit request extensions and mounted mocks. The handler uses synthetic requests and responses and opens no sockets. The probe measures timeout configuration and exception handling. Real transport timing is outside its scope.

## Source and setup

The reference is [`encode/httpx` at `b5addb64f0161ff6bfe94c124ef76f6a1fba5254`](https://github.com/encode/httpx/commit/b5addb64f0161ff6bfe94c124ef76f6a1fba5254). It identifies itself as 0.28.1 and is 24 commits ahead of the [0.28.1 release tag](https://github.com/encode/httpx/releases/tag/0.28.1). The probe compares five installed HTTPX source files against the reference checkout before running.

From the study directory, use Python 3.10 or later and keep the dependency checkout and installation separate:

```sh
git clone --no-checkout https://github.com/encode/httpx.git ../httpx-baseline
git -C ../httpx-baseline checkout --detach b5addb64f0161ff6bfe94c124ef76f6a1fba5254
python3 -m venv .venv
.venv/bin/python -m pip install ../httpx-baseline httpcore==1.0.9
```

After setup, run the probe and its unittest suite locally:

```sh
export OSI_UPSTREAM_ROOT=../httpx-baseline
.venv/bin/python timeout_lab.py
.venv/bin/python -m unittest -v test_timeout_lab
```

The probe emits JSON. The unit tests check 15 observations and two negative controls. The controls deliberately expect an incorrect exception type or a missing timeout extension and verify that the probe reports failure.

HTTPX is distributed under its [BSD 3-Clause license](https://github.com/encode/httpx/blob/b5addb64f0161ff6bfe94c124ef76f6a1fba5254/LICENSE.md). HTTPX and its dependencies are installed separately.
