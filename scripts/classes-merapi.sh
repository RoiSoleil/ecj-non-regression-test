#!/usr/bin/env bash
set -euo pipefail
REF="$1"
REPOSITORY=RoiSoleil/merapi
NAME="merapi-$REF-linux-x86_64"
RELEASE="https://github.com/$REPOSITORY/releases/download/$REF"
if [[ ! "$REF" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "not a tag or a commit: $REF" >&2
  exit 1
fi
if [[ "$REF" = v* ]] && curl -fsSL --retry 3 -o SHA256SUMS "$RELEASE/SHA256SUMS"; then
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 10 -o "$NAME.tar.gz" "$RELEASE/$NAME.tar.gz"
  grep -F " $NAME.tar.gz" SHA256SUMS | sha256sum -c -
  tar xzf "$NAME.tar.gz"
  cp "$NAME/merapi" merapi
  cp "$NAME/lib/merapi-maven.jar" merapi-maven.jar
  echo "Merapi: published archive $NAME.tar.gz"
else
  git clone -q --filter=blob:none "https://github.com/$REPOSITORY.git" merapi-src
  git -C merapi-src fetch -q origin "$REF" && git -C merapi-src checkout -q --detach FETCH_HEAD || git -C merapi-src checkout -q --detach "$REF^{commit}"
  rustup toolchain install stable --profile minimal --no-self-update
  rustup default stable
  bash scripts/build-merapi.sh merapi-src merapi merapi-maven.jar
  echo "Merapi: built from $(git -C merapi-src rev-parse HEAD)"
fi
./merapi --version | head -1
sha256sum merapi merapi-maven.jar
