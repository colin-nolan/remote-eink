![Tests](https://github.com/colin-nolan/remote-eink/actions/workflows/main.yml/badge.svg)
[![Code Coverage](https://codecov.io/gh/colin-nolan/remote-eink/branch/master/graph/badge.svg)](https://codecov.io/gh/colin-nolan/remote-eink)

# Remote eInk
_A server that can be used to remotely control a display, such as eink screen._

## OpenAPI
The OpenAPI specification can be viewed here:
[https://colin-nolan.github.io/remote-eink/swagger-ui/](https://colin-nolan.github.io/remote-eink/swagger-ui/)


## Troubleshooting
### RPi.GPIO gcc10 issue
A generic error when compiling [RPi.GPIO](https://pypi.org/project/RPi.GPIO/) may be
[caused by a change in gcc10](https://forum.manjaro.org/t/pip-install-rpi-gpio-fail/25788/5):
```
collect2: error: ld returned 1 exit status
error: command '/usr/bin/arm-linux-gnueabihf-gcc' failed with exit code 1
```
It can be avoided by setting `CFLAGS`, e.g.:
```
CFLAGS="-fcommon" poetry install
```

## Legal
[AGPL v3.0](LICENSE). Copyright 2020, 2021, 2022 Colin Nolan.

This work is in no way related to the company that I work for.
