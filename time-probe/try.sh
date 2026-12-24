#!/bin/bash
# usage: try.sh OUT tests...
out=$1; shift; rm -rf $out; mkdir -p $out
cd /home/user/tether-1911
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 QT_QPA_PLATFORM=offscreen NAPARI_ASYNC=0 TETHER_REQUIRE_WINDOW_ACTIVATION=1 TETHER_TIME_PROBE_DIR=$out PYTHONPATH=$PWD/src:$PWD/time-probe xvfb-run -a python -m pytest -p time_probe -q -m "not large and not sidecar and not deep and not bioformats and not workstation and not reference_download" "$@"
