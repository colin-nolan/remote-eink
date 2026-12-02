fix:
    just format
    just lint

format fail="false":
    poetry run ruff format {{ if fail == "false" { "" } else { "--check" } }}

lint fail="false":
    poetry run ruff check {{ if fail == "false" { "--fix" } else { "" } }}

typecheck:
    poetry run pyright --pythonpath "$(poetry env info --executable)"

check fail="false":
    just format "{{ fail }}"
    just lint "{{ fail }}"
    just typecheck

setup:
    poetry sync -E webserver

test:
    poetry run coverage erase
    poetry run coverage run -m unittest discover -v -s test -t .
    poetry run coverage combine
    poetry run coverage report
    poetry run coverage xml

build:
    poetry build

docs:
    npx --yes @redocly/cli@2.86.0 lint src/remote_eink/openapi.yml --extends=spec
    mkdir -p site
    npx --yes @redocly/cli@2.86.0 bundle src/remote_eink/openapi.yml --output=site/openapi.json
    printf 'window.openapi = ' > site/openapi.js
    cat site/openapi.json >> site/openapi.js
    cp docs/index.html scripts/swagger-initializer.js site/
