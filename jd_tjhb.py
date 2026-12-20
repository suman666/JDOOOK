# -*- coding: utf-8 -*-
'''
new Env('天天抽红包');
20 8 * * * jd_tjhb.py
版本：20261221
'''
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) or '.')
from _boot import run
run(__file__)
