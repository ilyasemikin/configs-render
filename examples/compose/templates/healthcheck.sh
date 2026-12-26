#!/bin/sh
set -eu
endpoint='${HEALTH_URL}'
curl --fail "$endpoint"
