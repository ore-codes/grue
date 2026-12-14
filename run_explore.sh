#!/bin/zsh -i
source ~/grue-venv/bin/activate
cd ~/projects/grue
GRUE_API_KEY=$GRUE_HOSTED_API_KEY GRUE_BASE_URL=https://openrouter.ai/api/v1 GRUE_MODEL=qwen/qwen-2.5-72b-instruct python -u run_experiment.py --variant all-fixes+budget+hints+explore --runs 10 --max-turns 80 --seed 0
