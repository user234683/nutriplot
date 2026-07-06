# Work around for this error when matplotlib is using the tkinter backend:
# _tkinter.TclError: invalid command name ".!navigationtoolbar2tk.!button2"
import matplotlib
matplotlib.use('agg', force=True)

import plotnine as plt
from plotnine.composition import plot_layout, plot_annotation
import polars as pl
import pandas as pd
import datetime as dt
import os.path
import time
import math

plt.theme_set(plt.theme_bw())

def ideal_date_figure_width(limits=None, num_days=None, max_width=18):
    if limits:
        num_days = (limits[1] - limits[0]).days + 1
    return max(4, min(max_width, num_days*6/25))

def date_scale(g, limits=None, num_days=None, max_width=18, scale_figure=False):
    if limits:
        num_days = (limits[1] - limits[0]).days + 1
    width = ideal_date_figure_width(limits=limits, num_days=num_days)
    g += plt.scale_x_datetime(
            date_breaks=str(math.ceil(num_days/30*6/width)) + ' days',
            limits = limits,
        )
    if scale_figure:
        g += plt.theme(figure_size=(width,4))
    return g
