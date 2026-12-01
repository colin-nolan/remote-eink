#!/usr/bin/env bash

set -euf -o pipefail

script_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")" > /dev/null 2>&1 && pwd)"
repository_root_directory="$(cd "${script_directory}" && git rev-parse --show-toplevel)"

pushd "${repository_root_directory}" > /dev/null

PYTHONPATH=src coverage run -m unittest discover -v -s test -t .
coverage combine
coverage report

popd > /dev/null
