@echo off
rem Copy this file to config.bat and edit the values.
rem Truth coordinate of the antenna (degrees, degrees, ellipsoidal height in metres).
rem Use the same reference frame as the receiver output (CLAS: ITRF, current epoch).
set LAT=32.000000000
set LON=130.000000000
set HGT=0.0000
rem Outlier threshold in metres (horizontal) and merge window in seconds.
set TH=0.10
set MERGE=10
