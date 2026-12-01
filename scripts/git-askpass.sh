#!/bin/sh
# Git invokes this only while fetching the pinned engine in CI.
case "$1" in
  *Username*) printf '%s\n' x-access-token ;;
  *Password*) printf '%s\n' "$PLATFORM_READ_KEY" ;;
esac
