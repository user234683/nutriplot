import sys
import os

# Fix Python's hopelessly broken relative imports
if __name__ == '__main__' and __package__ is None:
    sys.path.insert(0, '..')
    __package__ = os.path.basename(os.path.dirname(__file__))

print('Importing polars... ', end='')
import polars as pl
import polars.selectors as cs
print('Done.')
import datetime as dt
import time

print('Importing nutrition...')
from . import config
from . import nutrition
wl, fdc = nutrition.wl, nutrition.fdc
print('Done.')

print('Interactive mode activated. Type exit() to exit.')

print('Common command examples:')
commands = [
'wl.red_flags()',
'wl.output_fdc_correlation_worksheet()',
"wl.predict_ingredient_coefficients(waistline_id, [fdc_id1, fdc_id2,...])",
"wl.predict_ingredient_coefficients(1062, [167536, 2706153])",
"wl.output_manual_fdc_nutrients_worksheet('vitamin-b7')",
"wl.output_manual_fdc_nutrients_worksheet(['vitamin-k1', 'vitamin-k2'])",
"wl.output_plots()",
"output_plots(['magnesium', 'selenium'])",
"wl.top_missing_foods('vitamin-b7')",
"wl.search_food_by_name('cheese')",
"fdc.search('ground beef') or fdc.search('ground beef', 'vitamin-b7')",
]
for command in commands:
    print('\t' + command)
print('Specifying date ranges example: wl.output_plots(start_date=dt.date(2026, 3, 17), end_date=dt.date(2026,6,23))')