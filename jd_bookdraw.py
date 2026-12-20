# -*- coding: utf-8 -*-
'''
new Env('读书抽奖');
30 8 * * * jd_bookdraw.py
版本：20261221
'''
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) or '.')
from _boot import run
run(__file__)
