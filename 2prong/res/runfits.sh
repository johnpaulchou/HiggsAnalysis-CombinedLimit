#!/bin/bash
set -e

./makebkgworkspace.py --region signal --sigtype eta
./makesigworkspace.py --region signal --sigtype eta --imass 0
./drawfits.py --no-drawSignal

./makebkgworkspace.py --region signal --sigtype etaprime
./makesigworkspace.py --region signal --sigtype etaprime --imass 0
./drawfits.py --no-drawSignal
