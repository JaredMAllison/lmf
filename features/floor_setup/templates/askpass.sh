#!/bin/sh
# Git askpass helper. Prints the token read at run time from the file named
# by LMF_TOKEN_FILE; the token itself is never stored in this script.
case "$1" in
  Username*) echo "x-access-token" ;;
  *) exec cat "$LMF_TOKEN_FILE" ;;
esac
