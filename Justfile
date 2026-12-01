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

# Install runtime and development dependencies, including server integration tests.
setup:
    poetry sync -E webserver

# Run the suite and produce terminal and Codecov reports.
test:
    poetry run coverage erase
    poetry run coverage run -m unittest discover -v -s test -t .
    poetry run coverage combine
    poetry run coverage report
    poetry run coverage xml

build:
    poetry build
