#!/usr/bin/env bash
# Builds the demo repository: a healthy main branch, and one branch per planted failure.
# The first line of each patch is its commit message.
set -euo pipefail

target="${1:?usage: demo/build.sh NEW_FOLDER}"
source="$(cd "$(dirname "$0")" && pwd)"

commit() {
  git -c user.name="RedToGreen demo" -c user.email="demo@redtogreen.invalid" \
    -c commit.gpgsign=false commit --quiet --message "$1"
}

mkdir "$target"
cp -R "$source/project/." "$target"
cd "$target"
git init --quiet --initial-branch main
git add --all
commit "Add shipping prices, carriers and tracking"

for patch in "$source"/failures/*.patch; do
  git switch --quiet --create "$(basename "$patch" .patch)" main
  git apply --index "$patch"
  commit "$(head -n 1 "$patch")"
done
git switch --quiet main
