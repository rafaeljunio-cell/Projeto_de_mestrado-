#!/usr/bin/env bash
# Roda a extração com as opções de pipeline/config.yaml.
cd "$(dirname "$0")/pipeline"
python3 -m sorf_pipeline run "$@"
