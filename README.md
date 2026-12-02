![Tests](https://github.com/colin-nolan/remote-eink/actions/workflows/main.yml/badge.svg)
[![Code Coverage](https://codecov.io/gh/colin-nolan/remote-eink/branch/master/graph/badge.svg)](https://codecov.io/gh/colin-nolan/remote-eink)

# Remote eInk
_A server that can be used to remotely control a display, such as eink screen._

## OpenAPI
The OpenAPI specification can be viewed here:
[https://colin-nolan.github.io/remote-eink/](https://colin-nolan.github.io/remote-eink/)

Swagger UI provides interactive documentation for `src/remote_eink/openapi.yml`;
GitHub Actions publishes it. Pull requests validate the schema and build the site; default-branch
pushes deploy it to GitHub Pages. Generated files are not committed.

To build locally, install Node.js 24 and Just, then run:

```sh
just docs
```

Open `site/index.html` directly in your browser; no local server is needed. The API
definition is embedded as JavaScript. Internet access is needed to load Swagger UI
from its CDN. Set `serverUrl` to your remote eInk server, then use
**Try it out** to send requests. The server must be reachable from your browser and
allow cross-origin requests from the hosted documentation. Use an HTTPS API URL
with the hosted docs. Requests made from a local file use a `null` origin, which
the API server must allow through CORS.

## Legal
[AGPL v3.0](LICENSE). Copyright 2020, 2021, 2022 Colin Nolan.

This work is in no way related to the company that I work for.
