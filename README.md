![Tests](https://github.com/colin-nolan/remote-eink/actions/workflows/main.yml/badge.svg)
[![Code Coverage](https://codecov.io/gh/colin-nolan/remote-eink/branch/master/graph/badge.svg)](https://codecov.io/gh/colin-nolan/remote-eink)

# Remote eInk
_A server that can be used to remotely control a display, such as eink screen._

Requires Python 3.14-3.15.

## Cycling settings

For displays using `AutoCyclingDisplayController`, each cycling property has its own `GET` and `PUT` endpoint:

| Endpoint under `/display/DISPLAY_ID` | JSON value |
| --- | --- |
| `/cycle-images` | `true` to enable cycling, `false` to disable it |
| `/cycle-randomly` | `true` for random order, `false` for sequential order |
| `/cycle-after-seconds` | Positive integer number of seconds between images |

For example, change the cycle time independently:

```sh
curl -X PUT http://localhost:8080/display/DISPLAY_ID/cycle-after-seconds \
  -H 'Content-Type: application/json' \
  -d '120'
```

Each endpoint returns its current value. Changing the interval restarts the countdown if cycling is enabled.
Changing random order preserves the countdown. Updating either value while cycling is disabled keeps it disabled.
Settings last until the server restarts.

## Legal
[AGPL v3.0](LICENSE). Copyright 2020, 2021, 2022, 2026 Colin Nolan.

This work is in no way related to the company that I work for.
