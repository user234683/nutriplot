import os
import re

CODE_DIR = os.path.dirname(os.path.realpath(__file__))
DATA_DIR = os.path.join(CODE_DIR, 'data')
PLOT_OUTPUT_DIR = os.path.join(CODE_DIR, 'plots')

WAISTLINE_FILE = None
TG_FILE = None
USDA_CSV_DIR = None
WAISTLINE_MODIFICATIONS = None

for file_name in os.listdir(DATA_DIR):
    file_path = os.path.join(DATA_DIR, file_name)
    if re.fullmatch(r'waistline_export.+\.json', file_name):
        WAISTLINE_FILE = file_name
    if re.fullmatch(r'TrackAndGraph.+\.csv', file_name):
        TG_FILE = file_name
    if file_name.startswith('FoodData_Central') and os.path.isdir(file_path):
        USDA_CSV_DIR = file_path
    if file_name == 'food.parquet':
        USDA_CSV_DIR = DATA_DIR

try:
    from .user_config import *
except ImportError:
    pass
