#!/bin/bash
# usage: parts.sh OUT I...   the parts of the leg given, each as CI's process I of 6
out=$1; shift; mkdir -p $out
for i in "$@"; do ./try.sh $out/$i --process-part=$i/6 -p no:cacheprovider > $out/$i.log 2>&1; done
