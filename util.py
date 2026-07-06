import polars as pl

def filter_between_dates(df, start_date, end_date):
    if start_date:
        df = df.filter(pl.col('date') >= start_date)
    if end_date:
        df = df.filter(pl.col('date') <= end_date)
    return df

def as_str_list(argument):
    if isinstance(argument, str):
        return [argument]
    elif isinstance(argument, list) or isinstance(argument, tuple):
        return argument
    else:
        raise TypeError(f'Unsupported argument type: {type(argument)} for '
                        f'{str(argument)}')
