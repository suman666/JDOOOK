# -*- coding: utf-8 -*-
'''
new Env('天天领豆');
10 8 * * * jd_tjld.py
版本：20261221
'''
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) or '.')
from _boot import run
run(__file__)
