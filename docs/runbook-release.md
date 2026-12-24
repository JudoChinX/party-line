# Runbook: cutting a release

Pushing a `v*` tag runs CI. If it passes, CI builds `party-line.sh` and creates the GitHub Release, with its notes taken
from `CHANGELOG.md`.

1. On a branch, set the version in `pyproject.toml` and `party_line/__init__.py`. A test fails if the two differ.
2. In `CHANGELOG.md`, move everything under `[Unreleased]` into a new `## [X.Y.Z] - YYYY-MM-DD` section.
   `sh utils/release-notes.sh X.Y.Z` prints them as the release will have them.
3. Check that the README's [Tested on](../README.md#tested-on) table is still true.
4. Try the installer on a real MiSTer: `sh utils/build-installer.sh`, copy `dist/party-line.sh` to the card's `Scripts`
   folder, run it from the Scripts menu, then run `rt4k --version` and `rt4k status`.
5. Merge the pull request, then tag the merged commit:

   ```sh
   git fetch origin
   git tag vX.Y.Z origin/main
   git push origin vX.Y.Z
   ```

6. Check the [release page](https://github.com/JudoChinX/party-line/releases): the notes are right, and `party-line.sh`
   and `party-line.sh.sha256` are attached.

If CI fails after tagging, no release is made. Fix it on `main`, delete the tag (`git push origin :refs/tags/vX.Y.Z` and
`git tag -d vX.Y.Z`) and tag again.
