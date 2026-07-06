import json
import polars as pl
import polars.selectors as cs
import math
import collections
import csv
from .config import (DATA_DIR, CODE_DIR, WAISTLINE_FILE, USDA_CSV_DIR,
                    WAISTLINE_MODIFICATIONS, PLOT_OUTPUT_DIR)
import os.path
import datetime as dt
import time
from functools import partial
import statistics
from .util import filter_between_dates, as_str_list

def _load_nutrient_definitions():
    nutrient_table_schema = {
        'nutrient': pl.String,
        'name': pl.String,
        'waistline': pl.String,
        'predict': pl.Enum(['linear', 'log']),
        'plot': pl.Boolean,
        'unit': pl.String,
        'rda': pl.Float32,
        'target': pl.Float32,
        'from_fdc': pl.String,
    }
    user_nutrient_table_path = os.path.join(DATA_DIR, 'nutrient-table.csv')
    if os.path.exists(user_nutrient_table_path):
        path = user_nutrient_table_path
    else:
        path = os.path.join(CODE_DIR, 'nutrient-table.csv')
    return pl.read_csv(path, schema = nutrient_table_schema)

class Timer():
    def __init__(self, name):
        self.name = name
        self.start = time.time()
    def finish(self):
        print(f'{self.name}: {time.time() - self.start}s')


NUTRIENT_TABLE = _load_nutrient_definitions()
NUTRIENT_DICT = NUTRIENT_TABLE.rows_by_key(key=['nutrient'], named=True, unique=True)
NUTRIENTS = list(NUTRIENT_TABLE['nutrient'])
FDC_NUTRIENTS = list(NUTRIENT_TABLE.filter(pl.col('from_fdc').is_not_null())['nutrient'])
FDC_DATA_TYPES = [
    'market_acquistion',
    'agricultural_acquisition',
    'branded_food',
    'foundation_food',
    'sample_food',
    'survey_fndds_food',
    'experimental_food',
    'sub_sample_food',
    'sr_legacy_food',
]

def check_nutrient_args(nutrients):
    nutrients = as_str_list(nutrients)
    for n in nutrients:
        if n not in NUTRIENTS:
            raise ValueError(f'{n} is not a valid nutrient name.')
    return nutrients

class USDAFDCData:
    food_nutrient_parquet_path = os.path.join(USDA_CSV_DIR, 'food_nutrient.parquet')
    food_parquet_path = os.path.join(USDA_CSV_DIR, 'food.parquet')
    pivoted_fdc_path = os.path.join(USDA_CSV_DIR, 'fdc_foods_pivoted.parquet')
    def __init__(self, wl_for_filtering=None):
        self.equiv_df = self._read_equivalent_foods()
        fdc_filter_ids = None
        if wl_for_filtering is not None:
            fdc_filter_ids = self._gather_fdc_filter_ids(wl_for_filtering)
        self.food_codes = self._read_food_codes()
        self.discontinued_food_codes = self._read_discontinued_food_codes()
        self.fdc_foods = self._read_fdc(fdc_filter_ids)
        self._load_and_populate_manual_nutrients()

    def _read_raw_fdc_tables(self):
        '''returns fdc_nutrition, fdc_foods'''     
        if not os.path.exists(self.food_nutrient_parquet_path):
            print('Converting food_nutrient.csv to parquet')
            fdc_nutrition = pl.scan_csv(
                os.path.join(USDA_CSV_DIR, 'food_nutrient.csv'),
                schema = {
                    'id': pl.UInt64,
                    'fdc_id': pl.UInt32,
                    'nutrient_id': pl.UInt16,
                    'amount': pl.Float64,
                    'data_points': pl.UInt32,
                    'derivation_id': pl.UInt64,
                    'min': pl.Float64,
                    'max': pl.Float64,
                    'medium': pl.Float64,
                    'loq': pl.Float64,
                    'footnote': pl.String,
                    'min_year_acquired': pl.String,
                    'percent_daily_value': pl.String,
                },
            ).select('fdc_id', 'nutrient_id', 'amount')
            # Prevent reading csv more than once
            fdc_nutrition = fdc_nutrition.collect().lazy()
            fdc_nutrition.sink_parquet(self.food_nutrient_parquet_path)
            print('Done.')
        else:
            fdc_nutrition = pl.scan_parquet(self.food_nutrient_parquet_path)

        if not os.path.exists(self.food_parquet_path):
            print('Converting food.csv to parquet')
            fdc_foods = pl.scan_csv(
                os.path.join(USDA_CSV_DIR, 'food.csv'),
                schema = {
                    'fdc_id': pl.UInt32,
                    'data_type': pl.Enum(FDC_DATA_TYPES),
                    'description': pl.String,
                    'food_category_id': pl.String,
                    'publication_date': pl.String,
                },
            ).select('fdc_id', 'data_type', 'description').rename(
                {'description': 'name'}
            )
            # Prevent reading csv more than once
            fdc_foods = fdc_foods.collect().lazy()
            fdc_foods.sink_parquet(self.food_parquet_path)
            print('Done.')
        else:
            fdc_foods = pl.scan_parquet(self.food_parquet_path)
        return fdc_nutrition, fdc_foods

    def _read_food_codes(self):
        FOUNDATION_SCHEMA = {
            'fdc_id': pl.UInt32,
            'NDB_number': pl.UInt64,
            'footnote': pl.String,
        }
        LEGACY_SCHEMA = {
            'fdc_id': pl.UInt32,
            'NDB_number': pl.UInt64,
        }
        SURVEY_SCHEMA = {
            'fdc_id': pl.UInt32,
            'food_code': pl.UInt64,
            'wweia_category_code': pl.String,
            'start_date': pl.String,
            'end_date': pl.String,
        }
        concat_list = []
        directory = os.path.join(CODE_DIR, 'food_codes')
        for file_name in os.listdir(directory):
            path = os.path.join(directory, file_name)
            if file_name.startswith('foundation_food'):
                concat_list.append(
                    pl.scan_csv(path, schema = FOUNDATION_SCHEMA).select(
                        'fdc_id',
                        pl.col('NDB_number').alias('food_code'),
                        pl.lit('foundation_food').cast(
                            pl.Enum(FDC_DATA_TYPES)
                        ).alias('data_type'),
                    )
                )
            elif file_name.startswith('sr_legacy_food'):
                concat_list.append(
                    pl.scan_csv(path, schema = LEGACY_SCHEMA,).select(
                        'fdc_id',
                        pl.col('NDB_number').alias('food_code'),
                        pl.lit('sr_legacy_food').cast(
                            pl.Enum(FDC_DATA_TYPES)
                        ).alias('data_type')
                    )
                )
            elif file_name.startswith('survey_fndds_food'):
                concat_list.append(
                    pl.scan_csv(path, schema = SURVEY_SCHEMA).select(
                        'fdc_id',
                        'food_code',
                        pl.lit('survey_fndds_food').cast(
                            pl.Enum(FDC_DATA_TYPES)
                        ).alias('data_type'),
                    )
                )
        return pl.concat(concat_list).unique()

    def _read_discontinued_food_codes(self):
        directory = os.path.join(CODE_DIR, 'food_codes')
        discontinued_list = []
        for file_name in sorted(os.listdir(directory)):
            if not file_name.startswith('Discontinued_Food_Codes_between'):
                continue
            path = os.path.join(directory, file_name)
            df = pl.read_excel(
                path, engine='calamine', read_options={"header_row": 1},
                columns = [0,3]
            )
            df.columns = ['old_code', 'new_code']
            # First ensure it is a string, then strip unnecessary characters
            # and replace any resultant blank strings with null
            df = df.with_columns(
                pl.col('old_code').cast(pl.UInt64),
                pl.col('new_code')
                    .cast(pl.String)
                    .str.replace_all(';', '')
                    .str.strip_chars()
                    .replace('', None)
                    .str.split('\n')
                    .cast(pl.List(pl.UInt64))
            ).explode('new_code')
            discontinued_list.append(df)

        result = discontinued_list[0]
        for df in discontinued_list[1:]:
            # First, handle cases where the new code we currently have
            # is itself superceded later
            newer_df = df.rename({
                'old_code': 'new_code',
                'new_code': 'newer_code',
            })
            result = result.join(
                newer_df, on='new_code', how='left'
            ).with_columns(
                pl.when(pl.col('newer_code').is_not_null()).then(
                    pl.col('newer_code')
                ).otherwise(pl.col('new_code')).alias('new_code')
            ).drop('newer_code')
            # Now append 
            result = pl.concat([result, df])

        # In a few cases, codes get mapped to multiple codes in one
        # release, then some of those in turn get mapped to the same code,
        # leading to duplicate rows
        result = result.unique()

        # In the future there could be cases where a code gets mapped to
        # multiple codes and then later one of those gets retired, leaving us
        # with a code mapped to one or more new codes as well as null. Filter
        # out the nulls in these cases
        result = result.filter(
            ~pl.col('old_code').is_duplicated()
            | pl.col('new_code').is_not_null()
        )
        return result.lazy()
        

    def _read_pivoted_fdc_foods(self):
        if os.path.exists(self.pivoted_fdc_path):
            return pl.scan_parquet(self.pivoted_fdc_path)

        fdc_nutrition, fdc_foods = self._read_raw_fdc_tables()
        print('Filtering, pivoting, & cross-filling fdc_nutrition table. This may take awhile.')

        # TODO: Check if we need to filter out historical records. Are they inaccurate?
        # Example: https://fdc.nal.usda.gov/food-details/322228/nutrients
        # vs. https://fdc.nal.usda.gov/food-details/746772/nutrients

        # Filter out branded foods, since they may contain added nutrients or
        # unusual units.
        # sample foods are not always included in a foundation food, but there
        # are only 119 instances of this, and these are most likely outdated
        # Most of these have an equivalent foundation food. There are maybe
        # some instances in which these have data not present in the foundation
        # food. Example:
        # FDCID 321829 contains Phytofluene whereas 170379 and 169967 don't

        # TODO: Currently sample foods do not appear in the food_nutrient
        # table. Assemble nutrition info from sub_sample foods so we can
        # filter them out

        fdc_foods = fdc_foods.filter(
            (pl.col('data_type') == 'foundation_food')
            | (pl.col('data_type') == 'sr_legacy_food')
            | (pl.col('data_type') == 'survey_fndds_food')
            | (pl.col('data_type') == 'sample_food')
            | (pl.col('data_type') == 'sub_sample_food')
        )
        # This will speed up the pivot
        fdc_nutrition = fdc_nutrition.join(fdc_foods, on='fdc_id', how='semi')

        # Build list of expressions to extract desired nutrients from
        # the raw FDC Nutrient ID columns
        nutrient_extraction_exprs = []
        all_fdc_nut_ids_used = set()
        for nutrient_info in NUTRIENT_TABLE.to_dicts():
            if not nutrient_info.get('from_fdc'):
                continue
            nutrient = nutrient_info['nutrient']
            from_fdc = nutrient_info['from_fdc'].replace(' ', '')

            when_then_chain = pl   # when.then chain to extract this nutrient

            # For each extraction strategy, add a new .when.then to the chain
            for expression in from_fdc.split(','):                
                pl_summands = []
                fdc_nut_ids = []
                for summand in expression.split('+'):
                    mult_split = summand.split('*')
                    if len(mult_split) == 2:
                        multiplier, fdc_nut_id = mult_split
                    else:
                        multiplier = 1
                        fdc_nut_id = summand
                    pl_summands.append(pl.col(fdc_nut_id)*float(multiplier))
                    fdc_nut_ids.append(fdc_nut_id)

                when_then_chain = when_then_chain.when(
                    pl.all_horizontal(pl.col(fdc_nut_ids).is_not_null())
                ).then(
                    pl.sum_horizontal(pl_summands)
                )
                all_fdc_nut_ids_used.update(fdc_nut_ids)

            when_then_chain = when_then_chain.alias(nutrient)
            nutrient_extraction_exprs.append(when_then_chain)
        
        all_fdc_nut_ids_used = list(map(int, all_fdc_nut_ids_used))

        fdc_nutrition = fdc_nutrition.filter( # Filter before pivoting
            pl.col('nutrient_id').is_in(all_fdc_nut_ids_used)
        # Create columns for each FDC nutrient id
        # e.g. columns 1089, 1086, ... for each unique nutrient_id value
        # in the rows of the nutrient table
        ).pivot(
            on = 'nutrient_id',
            index = 'fdc_id',
            on_columns = all_fdc_nut_ids_used,
            values = 'amount',
            aggregate_function = 'first', # fdc_id 2768188 has 1106 duplicated
        )

        # Set up the actual nutrient columns by summing and multiplying
        # from the FDC nutrient id columns.
        #  E.g. 1090, 1162, ... -> magnesium, vitamin-c, ...
        fdc_nutrition = fdc_nutrition.select(
            'fdc_id', *nutrient_extraction_exprs
        )

        # Include names in the table
        fdc_foods = fdc_foods.join(fdc_nutrition, on='fdc_id', how='left')

        # Include food codes in table
        fdc_foods = fdc_foods.join(
            self.food_codes.select('fdc_id', 'food_code'),
            on='fdc_id', how='left'
        )

        # TODO: Overwrite legacy values with non-null foundation food values

        # For each food, copy missing nutrients first from the the average of
        # foods with the same food code, then more broadly from foods with the
        # exact same name
        fdc_foods = fdc_foods.with_columns(
            pl.col(n).fill_null(
                pl.when(pl.col('food_code').is_not_null())
                .then(pl.col(n).mean().over(pl.col('food_code')))
            )
            for n in FDC_NUTRIENTS
        )
        fdc_foods = fdc_foods.with_columns(
            pl.col(n).fill_null(
                pl.col(n).mean().over(pl.col('name').str.to_lowercase())
            )
            for n in FDC_NUTRIENTS
        )


        fdc_foods = fdc_foods.collect().lazy() # Don't read more than once
        fdc_foods.sink_parquet(self.pivoted_fdc_path)
        print('Done.')
        return fdc_foods

    def _gather_fdc_filter_ids(self, waistline):
        fdc_correlations = waistline.fdc_correlations
        foods = waistline.foods
        # Gather all FDC IDs that were either referenced in the correlations
        # sheet, equivalences sheet, or are in the waistline database;
        # only return data for those
        fdc_imputation_ids = fdc_correlations.select('fdc_id').drop_nulls()
        fdc_barcodes = (foods
            .filter(pl.col('is_fdc') == True)
            .select(pl.col('barcode').str.strip_prefix('fdcId_').alias('fdc_id'))
            .drop_nulls()
            .cast(pl.UInt32)
        )
        equiv_ids = self.equiv_df.select('fdc_id')
        equiv_ids_similar = self.equiv_df.select(
            pl.col('similar_fdc_id').str.split(',').cast(pl.List(pl.UInt32)).alias('fdc_id')
        ).explode('fdc_id')
        fdc_foods = pl.concat(
            [fdc_imputation_ids, fdc_barcodes, equiv_ids, equiv_ids_similar]
        ).unique()
        fdc_filter_ids = fdc_foods.collect()['fdc_id']
        return fdc_filter_ids

    def _read_fdc(self, fdc_filter_ids=None):
        # Scan parquet files
        fdc_foods = self._read_pivoted_fdc_foods()
        if fdc_filter_ids is not None:
            fdc_foods = fdc_foods.filter(
                pl.col('fdc_id').is_in(fdc_filter_ids)
            )

        # Fill in missing nutrients from equivalencies
        fdc_foods = self._populate_equivalent_foods(fdc_foods)

        # Insert missing columns
        fdc_foods_schema = {
            'fdc_id': pl.UInt32,
            'name': pl.String,
            'food_code': pl.UInt64,
            'data_type': pl.Enum(FDC_DATA_TYPES),
            'portion': pl.UInt8,
            'unit': pl.String,
        }
        for nutrient in NUTRIENTS:
            fdc_foods_schema[nutrient] = pl.Float64
        fdc_foods = fdc_foods.match_to_schema(
            fdc_foods_schema, missing_columns='insert'
        ).with_columns(
            pl.col('portion').fill_null(100),
            pl.col('unit').fill_null('g'),
        )
        return fdc_foods

    def _load_and_populate_manual_nutrients(self):
        df = self.fdc_foods
        man_nutrients_df_schema={
            'portion': pl.Float64,
            'unit': pl.String,
            'name': pl.String,
            'fdc_id': pl.UInt32,
        }
        for nutrient in NUTRIENTS:
            man_nutrients_df_schema[nutrient] = pl.Float64

        for file_name in os.listdir(DATA_DIR):
            if not 'manual-fdc-nutrients' in file_name: continue
            if not file_name.endswith('.csv'): continue
            if 'worksheet' in file_name: continue

            man_nutrients_df = pl.read_csv(
                os.path.join(DATA_DIR, file_name),
                schema_overrides = man_nutrients_df_schema,
            )
            man_nutrients = set(man_nutrients_df.columns) & set(NUTRIENTS)
            man_nutrients_df = man_nutrients_df.lazy()
            man_nutrients_df = man_nutrients_df.select(
                pl.all().name.suffix("_man")
            )
            df = df.join(
                man_nutrients_df,
                left_on='fdc_id', right_on='fdc_id_man', how='left'
            ).with_columns(
                pl.col(man_nutrients)
                .fill_null(
                    pl.col([n + '_man' for n in man_nutrients])
                    .mul(pl.col('portion').truediv('portion_man'))
                )
            ).drop(cs.ends_with('_man'))
        self.fdc_foods = df

    def _read_equivalent_foods(self):
        file_path = os.path.join(DATA_DIR, 'fdc_equivalencies.csv')
        if not os.path.exists(file_path): # Return blank dataframe
            print('fdc_equivalencies.csv not found, skipping.')
            return pl.LazyFrame((), schema={
                'fdc_id': pl.UInt32,
                'equivalent': pl.UInt8,
                'match_on': pl.String,
                'similar_fdc_id': pl.String,
            })
        equiv_df_schema={
            'fdc_id': pl.UInt32,
            'count': pl.UInt32,
            'name': pl.String,
            'equivalent': pl.UInt8,
            'match_on': pl.String,
            'similar_fdc_name': pl.String,
            'has_nutrients': pl.String,
            'similar_fdc_id': pl.String,
        }
        equiv_df = pl.scan_csv(
            file_path,
            schema_overrides = equiv_df_schema,
        ).select('fdc_id', 'equivalent', 'match_on', 'similar_fdc_id').filter(
            pl.col('equivalent') != 0
        )
        return equiv_df

    def _populate_equivalent_foods(self, df):
        equiv_df = self.equiv_df.with_columns(
            # Since all nutrients are coalesced across foods
            # with same name, can use any of these
            pl.col('similar_fdc_id').str.split(',').list.first().cast(pl.UInt32)
        ).join(
            df.select('fdc_id', pl.col(FDC_NUTRIENTS)), on='fdc_id', how='left'
        ).join(
            df.select('fdc_id', pl.col(FDC_NUTRIENTS)),
            left_on='similar_fdc_id', right_on='fdc_id', how='left',
            suffix='_sim'
        )
        # Scale the nutrient values of the similar food to line up with
        # the target food
        # Use .when.then on all the nutrient name columns so that
        # the one desired by match_on is used to perform the scaling
        multiplier = pl.when(pl.col('match_on').is_null()).then(1)
        for fdc_nut in ('calories', 'protein', 'potassium'): #fdc_nutrients:
            multiplier = (multiplier
                .when(pl.col('match_on') == fdc_nut)
                .then(pl.col(fdc_nut).truediv(fdc_nut + '_sim'))
            )
        equiv_df = equiv_df.with_columns(pl.col(FDC_NUTRIENTS).mul(multiplier))
        # Now take the first non-null for each nutrient in order of priority
        # based on equivalent column
        equiv_df = equiv_df.drop(FDC_NUTRIENTS).sort('equivalent').group_by(
            'fdc_id'
        ).agg(
            pl.col(n + '_sim' for n in FDC_NUTRIENTS).first(ignore_nulls=True)
        )
        # Now fill in these values for any null values in the main dataframe
        df = df.join(equiv_df, on='fdc_id', how='left').with_columns(
            pl.col(FDC_NUTRIENTS).fill_null(
                pl.col(n + '_sim' for n in FDC_NUTRIENTS)
            )
        ).drop(cs.ends_with('_sim'))

        return df

    def _fdc_foods_by_usage_count(self, wl, start_date, end_date=None):
        df = filter_between_dates(wl.food_diary, start_date, end_date)
        df = df.select('id')
        df = df.join(wl.foods.select(pl.col('id', 'barcode', 'is_fdc')), on='id', how='left')
        df = df.join(wl.fdc_correlations, left_on = 'id', right_on='waistline_id', how='left')
        df = df.select(
            pl.col('fdc_id').fill_null(
                pl.when(pl.col('is_fdc') == True).then(
                    pl.col('barcode').str.strip_prefix('fdcId_')
                    .cast(pl.UInt32, strict=False)
                )
            )
        ).drop_nulls('fdc_id')
        # Find counts of all the foods between these dates
        df = df.group_by(pl.col('fdc_id')).len(name='count')
        df = df.sort(by='count', descending=True)
        return df

    def _output_manual_fdc_nutrients_worksheet(
        self, wl, nutrients, start_date, end_date=None
    ):
        df = self._fdc_foods_by_usage_count(wl, start_date, end_date)
        df = df.join(
            self.fdc_foods.select(
                pl.col(['fdc_id', 'name', 'portion', 'unit']),
                pl.col(nutrients),
            ),
            on='fdc_id', how='left'
        ).sort(by='count', descending=True)
        df.sink_csv(os.path.join(DATA_DIR, 'manual-fdc-nutrients-worksheet.csv'))

    # TODO: Remove repeat call to _read_pivoted_fdc_foods()
    def _output_equivalent_fdc_foods_worksheet(
        self, wl, nutrients, start_date, end_date=None
    ):
        counts = self._fdc_foods_by_usage_count(wl, start_date, end_date)

        # Make sure to include any fdc_id's from the equiv_df we already have
        # so they are not lost
        counts = counts.join(
            self.equiv_df.select('fdc_id').unique(),
            on='fdc_id', how='full', coalesce=True
        ).with_columns(pl.col('count').fill_null(0))

        fdc_foods = self._read_pivoted_fdc_foods().select(
            'fdc_id', 'name', *nutrients
        )
        # Lowercase the names to ensure correct comparison & grouping
        #fdc_names = fdc_foods.select('fdc_id', 'name')
        fdc_foods = fdc_foods.with_columns(pl.col('name').str.to_lowercase())

        # Bring names and nutrients over to the df
        foods_with_counts = counts.join(fdc_foods, on='fdc_id', how='left')

        def _string_part_equal_score(row):
            l_len, r_len = len(row['name_parts']), len(row['name_sim_parts'])
            min_len = min(l_len, r_len)
            score = 0
            # Skip first word since that is known to be equivalent
            for idx in range(1,min_len):
                if row['name_parts'][idx] == row['name_sim_parts'][idx]:
                    score += 1
                else:
                    break
            #if score == l_len and l_len == r_len:
            #    score += 1 # Add bonus if they are completely equal
            return score

        # Join other fdc_ids that have the same first word in name
        # and which have data for at least one missing nutrient
        # Strip 's' from end of the name to ensure plurals
        # will be considered the same (e.g. egg vs eggs)
        df = foods_with_counts.join_where(fdc_foods, 
            (pl.col('name').str.split(',').list.first().str.strip_chars_end('s')
             == pl.col('name_right').str.split(',').list.first().str.strip_chars_end('s')),
            pl.any_horizontal(
                pl.col(nut).is_null() & pl.col(nut + '_right').is_not_null()
                for nut in nutrients
            )
        ).rename({
            'name_right': 'similar_fdc_name',
            'fdc_id_right': 'similar_fdc_id'
        })

        # Insert existing equivalency values, if any
        # This inserts the 'equivalent' and 'match_on' columns
        df = df.join(
            self.equiv_df.with_columns(
                pl.col('similar_fdc_id').str.split(',').cast(pl.List(pl.UInt32))
            ).explode('similar_fdc_id').unique(),
            on=['fdc_id', 'similar_fdc_id'], how='full', coalesce=True
        # Fill in missing counts and name for existing equivalency
        # rows that weren't already in here
        ).join(
            foods_with_counts.select('fdc_id', 'count', 'name'),
            on='fdc_id', how='left',
            suffix='_right',
        ).join(
            fdc_foods.select('fdc_id', 'name'),
            left_on='similar_fdc_id', right_on='fdc_id', how='left',
            suffix='_sim_right',
        ).with_columns(
            pl.col('count').fill_null(pl.col('count_right')),
            pl.col('name').fill_null(pl.col('name_right')),
            pl.col('similar_fdc_name').fill_null(pl.col('name_sim_right')),
        ).drop(
            'count_right', 'name_right', 'name_sim_right'
        )

        df = df.group_by('fdc_id', 'similar_fdc_name').agg(
            pl.exclude('similar_fdc_id').first(),
            pl.col('similar_fdc_id').str.join(','),
        ).with_columns(
            pl.col('name').str.split(',').alias('name_parts'),
            pl.col('similar_fdc_name').str.split(',').alias('name_sim_parts'),
        # Sort them by how many words at the beginning match
        ).sort(
            pl.col('count'),
            pl.col('fdc_id'),
            pl.struct('name_parts', 'name_sim_parts').map_elements(
                _string_part_equal_score,
                return_dtype = pl.UInt16,
            ),
            pl.col('similar_fdc_name'),
            descending = [True, True, True, False],
        ).select(
            'fdc_id',
            'count',
            'name',
            pl.col('equivalent').fill_null(0),
            'match_on',
            'similar_fdc_name',
            pl.concat_list(
                pl.when(
                    pl.col(nut).is_null()
                    & pl.col(nut + '_right').is_not_null()
                ).then(pl.lit(nut))
                for nut in nutrients
            ).list.drop_nulls().list.join(',').alias('has_nutrients'),
            'similar_fdc_id',
        ).sink_csv(os.path.join(DATA_DIR, 'fdc_equivalencies_worksheet.csv'))

    def search(self, keywords='', nutrients=[], data_types=[]):
        nutrients = check_nutrient_args(nutrients)
        data_types = as_str_list(data_types)
        for dt in data_types:
            if dt not in FDC_DATA_TYPES:
                raise ValueError(f'{dt} is not a valid FDC data type.')
        self.collect()
        keywords = keywords.lower().split(' ')
        filters = []
        cols = ['fdc_id', 'name', 'food_code', 'data_type', 'portion', 'unit']
        if keywords:
            filters = [
                pl.col('name').str.to_lowercase().str.contains(k)
                for k in keywords
            ]
        else:
            filters = []
        if data_types:
            filter_ = False
            for d in data_types:
                filter_ = filter_ | (pl.col('data_type') == d)
            filters.append(filter_)
        if nutrients:
            filters.append(pl.col(nutrients).is_not_null())
            cols += nutrients
        df = self.fdc_foods.filter(*filters).select(cols).collect()
        with pl.Config(tbl_rows=100, fmt_str_lengths=100,
            fmt_table_cell_list_len=20
        ):
            print(df)

    def collect(self):
        self.fdc_foods = self.fdc_foods.collect().lazy()

class WaistlineData:
    def __init__(self, file_path, previous_modifications=[]):
        with open(file_path, 'r', encoding='utf-8') as f:
            waistline_db = json.load(f)
        self.waistline_db = waistline_db
        if previous_modifications:
            self._revert_modifications(previous_modifications)
        self.load()
        self.fdc_correlations, self.fdc_correlations_raw = self._read_fdc_correlations()
        pass

    def load(self):
        self.food_diary = self._read_diary(self.waistline_db)
        self.foods = self._read_food_list(self.waistline_db)
        self._replace_retired_fdc_ids()
        self.food_diary_joined = None
        self.fdc_population_performed = False
        self.imputed_nutrients = set()
        self._load_and_populate_manual_nutrients()

    def _revert_modifications(self, previous_modifications):
        def _get_food_id_mapping(db):
            result = {}
            for food in db['foodList']:
                result[food['id']] = food
            return result
        current_food_dict = _get_food_id_mapping(self.waistline_db)
        for file_path, edited_file_path in previous_modifications:
            #path, ext = os.path.splitext(file_path)
            #edited_file_path = path + '_edited' + ext
            with open(file_path, 'r', encoding='utf-8') as f:
                initial_db = json.load(f)
            with open(edited_file_path, 'r', encoding='utf-8') as f:
                edited_db = json.load(f)
            initial_food_dict = _get_food_id_mapping(initial_db)
            edited_food_dict = _get_food_id_mapping(edited_db)
            for food_id in initial_food_dict.keys():
                init_nut = initial_food_dict[food_id].get('nutrition', {})
                edit_nut = edited_food_dict[food_id].get('nutrition', {})
                cur_nut = current_food_dict[food_id].get('nutrition', {})
                for nutrient, value in edit_nut.items():
                    if value is not None and init_nut.get(nutrient) is None:
                        if nutrient in cur_nut:
                            del cur_nut[nutrient]

    def _read_food_list(self, waistline_database):
        waistline_database = waistline_database.copy()

        # Setup schema for the waistline food list
        categories = waistline_database['settings']['foodlist']['labels']
        food_list_schema={
            'portion': pl.Float64,
            #'type': pl.String,
            'barcode': pl.String,
            'unit': pl.String,
            'name': pl.String,
            'brand': pl.String,
            #'archived': bool,
            'is_fdc': pl.Boolean,
            'id': pl.UInt16,
            'dateTime': pl.String,  # rename to date_added
            'custom_correlated_barcode': pl.String,
        }
        for nutrient in NUTRIENTS:
            food_list_schema[nutrient] = pl.Float64
        for category in categories:
            food_list_schema[category] = pl.Boolean

        # Mapping from waistline nutrient keys to our key names
        WL_NUTRIENT_KEYS = NUTRIENT_TABLE.rows_by_key(
            key=['waistline'], named=True, unique=True
        )

        # Create foods database
        for food in waistline_database['foodList']:
            # Transfer keys from nutrition to main dict
            if 'nutrition' in food:
                for wl_nutrient in food['nutrition'].keys():
                    if wl_nutrient in WL_NUTRIENT_KEYS:
                        # Use nutrient key naming in our database, not
                        # waistline's. E.g. we use "vitamin-b3",
                        # not "vitamin-pp"
                        nutrient = WL_NUTRIENT_KEYS[wl_nutrient]['nutrient']
                        food[nutrient] = food['nutrition'][wl_nutrient]
                del food['nutrition']
            # Now roll the categories into main dict as True for each
            if 'categories' in food:
                for category in food['categories']:
                    food[category] = True
            # Barcodes are a mess in Waistline DB
            barcode = str(food.get('barcode', ''))
            original_barcode = str(food.get('originalBarcode', ''))
            if not barcode and not original_barcode:
                food['is_fdc'] = False
            elif barcode.startswith('fdcId_'):
                food['is_fdc'] = True
            elif barcode.startswith('0') or original_barcode.startswith('0'):
                food['is_fdc'] = False
            elif len(barcode) > 7:
                food['is_fdc'] = False
            else:
                food['is_fdc'] = True

        foods = pl.from_dicts(waistline_database['foodList'], schema=food_list_schema)
        foods = foods.lazy()
        foods = foods.rename({'dateTime': 'date_added'})
        foods = foods.with_columns(
            *[pl.col(category).fill_null(False) for category in categories]
        )
        return foods

    def _read_diary(self, waistline_database):
        waistline_database = waistline_database.copy()
        diary_schema = {
            'id': pl.UInt16,
            'portion': pl.Float64,
            'quantity': pl.Float64,
            'date': pl.Date,
            'datetime_added': pl.Datetime,
            'category': pl.UInt8,
        }
        def _iterate_waistline_diary():
            for entry in waistline_database['diary']:
                date = dt.date(*(time.strptime(entry.get('dateTime'), '%Y-%m-%dT%H:%M:%S.%fZ')[0:3]))
                #date = dt.date.strptime(entry.get('dateTime'), '%Y-%m-%dT%H:%M:%S.%fZ')
                for item in entry.get('items', []):
                    if 'dateTime' in item:
                        item['datetime_added'] = dt.datetime.strptime(item['dateTime'], '%Y-%m-%dT%H:%M:%S.%fZ')
                    item['date'] = date
                    if 'category' in item:
                        item['category'] = int(item['category'])
                    yield item
        food_diary = pl.from_dicts(_iterate_waistline_diary(), schema=diary_schema)
        food_diary = food_diary.lazy()
        food_diary = food_diary.with_columns(pl.col('category').cast(pl.Enum(['Breakfast', 'Lunch', 'Dinner', 'Snacks'])))
        return food_diary

    def _replace_retired_fdc_ids(self):
        fdc_id_updates = self.foods.filter(pl.col('is_fdc') == True).select(
            'id', pl.col('barcode').str.strip_prefix('fdcId_').cast(pl.UInt32)
        # Filter for fdc_ids that are missing in the fdc_foods dataframe
        ).join(
            fdc.fdc_foods, left_on='barcode', right_on='fdc_id', how='anti'
        # Now find the corresponding food code
        ).join(
            fdc.food_codes, left_on='barcode', right_on='fdc_id'
        # Use the Discontinued Food Code Database to update the NDB codes
        ).drop('barcode').join(
            # Some codes get mapped to multiple items. We cannot know which
            # one to pick, so for now just limit us to cases where there is
            # one unambiguous mapping
            fdc.discontinued_food_codes.filter(
                pl.col('new_code').is_not_null(),
                ~pl.col('old_code').is_duplicated(),
            ),
            left_on='food_code', right_on='old_code', how='left'
        ).with_columns(
            pl.when(pl.col('new_code').is_not_null()).then(pl.col('new_code'))
                .otherwise(pl.col('food_code')).alias('food_code')
        # Now find the fdc_id in fdc_foods with that food code
        ).drop('new_code').join(
            # TODO: Check if there may be NDB codes that only have sample
            # or subsample items
            fdc.fdc_foods.select('food_code', 'fdc_id', 'data_type').filter(
                (pl.col('data_type') == 'foundation_food')
                | (pl.col('data_type') == 'survey_fndds_food')
                | (pl.col('data_type') == 'sr_legacy_food')
            # If there are multiple fdc_ids for the same fdc_code, prefer
            # choosing the fdc_id of the legacy item
            ).filter(
                (~pl.col('food_code').is_duplicated())
                | (pl.col('data_type') == 'sr_legacy_food')
            ),
            on='food_code', how='inner'
        ).select(
            'id',
            ('fdcId_' + pl.col('fdc_id').cast(pl.String))
                .alias('updated_barcode')
        )

        # Update the foods with the new fdc_ids
        self.foods = self.foods.join(
            fdc_id_updates, on='id', how='left'
        ).with_columns(
            pl.when(
                pl.col('updated_barcode').is_not_null()
            ).then(
                pl.col('updated_barcode')
            ).otherwise(pl.col('barcode')).alias('barcode')
        ).drop('updated_barcode')

    def join_food_diary(self):
        food_diary_joined = self.food_diary.join(self.foods, on='id', suffix='_food')
        food_diary_joined = food_diary_joined.with_columns(
            cs.matches(r'^' + nut + r'($|_|\-)')
            .mul(pl.col('quantity'))
            .mul(pl.col('portion'))
            .truediv(pl.col('portion_food'))
            for nut in NUTRIENTS
        )
        self.food_diary_joined = food_diary_joined

    def _read_fdc_correlations(self):
        file_path = os.path.join(DATA_DIR, 'fdc-correlations.csv')
        fdc_correlations_raw_schema = {
            'count': pl.UInt16,
            'name': pl.String,
            'brand': pl.String,
            'waistline_id': pl.UInt16,
            'barcode': pl.String,
            'fdc_id': pl.String,
            'scale_by': pl.String,
            'fdc_name': pl.String,
        }
        fdc_correlations_schema = {
            'waistline_id': pl.UInt16,
            'coefficient': pl.Float64,
            'fdc_id': pl.UInt32,
            'scale_by': pl.String,
        }
        if not os.path.exists(file_path):
            return (
                pl.LazyFrame((), schema=fdc_correlations_schema),
                pl.LazyFrame((), schema=fdc_correlations_raw_schema)
            )
        fdc_correlations_raw = pl.scan_csv(
            file_path,
            schema=fdc_correlations_raw_schema,
            null_values = '',
        ).unique('waistline_id', keep='first')

        fdc_correlations = fdc_correlations_raw.select(
            'waistline_id',
            pl.col('fdc_id').str.replace_all(' ', '').str.split('+'),
            'scale_by',
        ).explode('fdc_id').with_columns(
            pl.col('fdc_id').str.split('*')
        ).with_columns(
            coefficient=pl.when(pl.col('fdc_id').list.len() == 1).then(1)
                .otherwise(pl.col('fdc_id').list.get(0)).cast(pl.Float64),
            fdc_id=pl.col('fdc_id').list.last().cast(pl.UInt32),
        )
        return fdc_correlations, fdc_correlations_raw

    def predict_ingredient_coefficients(self, waistline_id, fdc_ids,
        predictors = None
    ):
        global np
        import numpy as np
        predictors = predictors or (
            'calories', 'saturated-fat', 'fat', 'fiber', 'protein', 'calcium',
            'cholesterol', 'sugars', 'iron', 'potassium'
        )
        wl_df = self.foods.filter(pl.col('id') == waistline_id).select(
            pl.col('id').cast(pl.String), *predictors
        ).collect()

        # Create new list with predictors that aren't null in waistline
        predictors = [p for p in predictors if wl_df[p].null_count() != 1]
        wl_df = wl_df.select('id', *predictors)

        fdc_df = pl.LazyFrame({'fdc_id': fdc_ids},schema={'fdc_id': pl.UInt32})
        fdc_df = fdc_df.join(fdc.fdc_foods, on='fdc_id', how='left').select(
            pl.col('fdc_id').alias('id').cast(pl.String), *predictors
        ).collect()

        # Least squares solve matrix equation Xc = y
        # where X is matrix where each column is a different fdc_id
        # and the rows are the nutrient values for that fdc_id
        # and y is the same thing but one column and it's for the waistline
        # item
        X = fdc_df.select(*predictors).to_numpy().T
        y = wl_df.select(*predictors).to_numpy().T
        coeffs, residuals, rank, s = np.linalg.lstsq(X, y, rcond=None)

        print('Before:')
        print(pl.concat([fdc_df, wl_df]).transpose(
            include_header=True, column_names='id'
        ))

        print('After:')
        fdc_df_scaled = fdc_df.with_columns(
            coeff=pl.Series(coeffs[:,0])
        ).select(
            'id',
            pl.col(predictors).mul(pl.col('coeff')),
        )
        print(pl.concat([fdc_df_scaled, wl_df]).transpose(
            include_header=True, column_names='id'
        ))
        print('Coefficients:', coeffs[:, 0])

    def output_fdc_correlation_worksheet(self, start_date=None, end_date=None):
        fdc_correlations, fdc_correlations_raw = pl.collect_all([
            self.fdc_correlations, self.fdc_correlations_raw
        ])
        fdc_correlations, fdc_correlations_raw = (
            fdc_correlations.lazy(), fdc_correlations_raw.lazy()
        )

        # Prepare a new fdc_correlations style table using latest data
        df = filter_between_dates(self.food_diary, start_date, end_date)

        # Find counts of all the foods between these dates
        df = df.group_by(pl.col('id')).len(name='count')

        # Merge with existing fdc_correlations data
        df = df.join(
            fdc_correlations_raw.filter(pl.col('fdc_id').is_not_null()),
            left_on='id', right_on='waistline_id',
            how='full', coalesce=True
        )

        # Join self.foods to df to prioritize database name, brand,
        # and barcode columns over the ones from previous correlation sheet
        # which could contain errors
        df = self.foods.select(
            'id', 'name', 'brand', 'barcode', 'Supplement', 'is_fdc'
        ).join(df, on='id', how='inner').rename({'id': 'waistline_id'})

        # Filter out foods that don't need an fdc correlation, including
        # foods that are supplements or that are themselves fdc items

        # Add a column 'is_in_fdc_foods' true if the barcode is in fdc_foods
        df = df.join(
            fdc.fdc_foods.select(
                'fdc_id', pl.lit(True).alias('is_in_fdc_foods')
            ),
            left_on=(
                pl.col('barcode').str.strip_prefix('fdcId_').cast(
                    pl.UInt32, strict=False
                ),
                pl.col('is_fdc')
            ),
            right_on=('fdc_id', True), how='left'
        ).with_columns(pl.col('is_in_fdc_foods').fill_null(False)).filter(
            # Get rid of supplements, unless the supplement already
            # has an fdc correlation
            (pl.col('Supplement') == False) | pl.col('fdc_id').is_not_null(),

            # Only include foods that are not in the fdc_foods table
            # Just because is_fdc is true doesn't mean it's in the fdc_foods
            # table, since it might be a branded fdc item
            (pl.col('is_in_fdc_foods') == False),

        ).drop('is_in_fdc_foods')

        # Add fdc_name column for easy reference
        fdc_names = fdc_correlations.select('waistline_id', 'fdc_id').join(
            fdc.fdc_foods.select('fdc_id', pl.col('name').alias('fdc_name')),
            on='fdc_id', how='left'
        ).group_by('waistline_id', maintain_order=True).agg(
            pl.col('fdc_name').str.join('\n')
        )
        # There seems to be a bug with sink_csv where the order of the names
        # joined by \n in cases of weighted multi correlations is random
        # despite the maintain_order=True in the group_by
        # This fixes it by forcing collection of the fdc_names before that
        fdc_names = fdc_names.collect().lazy()

        # Do a right join so that we have all rows of df, but we have
        # fdc_name from fdc_names and fdc_name_right from df, since
        # we want to overwrite with fdc_name column rather than reuse
        # possibly incorrect names from the existing fdc correlation sheet
        df = fdc_names.join(df, on='waistline_id', how='right')

        # Clean up columns and put them in the desired order
        df = df.select(
            pl.col('count'),
            pl.col('name').fill_null(pl.col('name_right')),
            pl.col('brand').fill_null(pl.col('brand_right')),
            pl.col('waistline_id'),
            pl.col('barcode').fill_null(pl.col('barcode_right')),
            pl.col('fdc_id'),
            pl.col('scale_by'),
            pl.col('fdc_name').fill_null(pl.col('fdc_name_right')),
        )

        df = df.sort(by='count', descending=True)
        df.sink_csv(os.path.join(DATA_DIR, 'fdc-correlations-worksheet.csv'))

    def output_equivalent_fdc_foods_worksheet(
        self, nutrients, start_date=None, end_date=None
    ):
        nutrients = check_nutrient_args(nutrients)
        fdc._output_equivalent_fdc_foods_worksheet(
            self, nutrients, start_date, end_date
        )

    def output_manual_fdc_nutrients_worksheet(
        self, nutrients, start_date=None, end_date=None
    ):
        nutrients = check_nutrient_args(nutrients)
        fdc._output_manual_fdc_nutrients_worksheet(
            self, nutrients, start_date, end_date
        )

    def output_manual_waistline_nutrients_worksheet(self):
        columns = ['id', 'portion', 'unit'] + NUTRIENTS
        file_path = os.path.join(DATA_DIR, 'manual-waistline-nutrients.csv')
        if not os.path.exists(file_path):
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(','.join(columns) + '\n')

    def retired_fdc_ids(self):
        missing_fdc_ids = self.foods.filter(pl.col('is_fdc') == True).select(
            'name',
            pl.col('barcode').str.strip_prefix('fdcId_').cast(pl.UInt32)
                .alias('fdc_id'),
        ).join(fdc.fdc_foods, on='fdc_id', how='anti').collect()

        print('Retired FDC IDs with retired food codes:')
        retired_food_codes = fdc.food_codes.join(
            fdc.discontinued_food_codes.filter(pl.col('new_code').is_null()),
            left_on='food_code', right_on='old_code', how='semi',
        ).collect()
        with pl.Config(tbl_rows=100, fmt_str_lengths=100,
            fmt_table_cell_list_len=20
        ):
            print(missing_fdc_ids.join(retired_food_codes, on='fdc_id'))

        print('Retired FDC IDs with food codes replaced by multiple candidates:')
        multiple_food_codes = fdc.food_codes.join(
            fdc.discontinued_food_codes.filter(
                pl.col('old_code').is_duplicated()
            ).group_by('old_code').agg('new_code'),
            left_on='food_code', right_on='old_code', how='inner',
        ).collect()
        with pl.Config(tbl_rows=100, fmt_str_lengths=100,
            fmt_table_cell_list_len=20
        ):
            print(missing_fdc_ids.join(multiple_food_codes, on='fdc_id'))

    def populate_from_fdc(self, overwrite_existing_fdc=True):
        if self.fdc_population_performed:
            return
        foods = self.foods
        fdc_correlations = self.fdc_correlations.select(
            pl.col('waistline_id'),
            pl.col('coefficient'),
            pl.col('fdc_id'),
            pl.col('scale_by').fill_null('calories'),
        )
        fdc_nutrients = NUTRIENTS
        fdc_data = fdc.fdc_foods.select(pl.col(['fdc_id'] + fdc_nutrients))
        foods = foods.join(
            fdc_correlations, left_on='id', right_on='waistline_id', how='left'
        )
        foods = foods.join(fdc_data, on='fdc_id', how='left', suffix='_fdc')

        # Cannot configure aggregation sum to propagate nulls
        # Closed as not planned without resolution or explanation
        # https://github.com/pola-rs/polars/issues/10016
        # https://github.com/pola-rs/polars/issues/14354
        # If the sum does not propagate nulls, will incorrectly result
        # in fdc nutrient entries which are null now being 0, messing up
        # the rest of the analysis
        def null_sum(col):
            return (
                pl.when(pl.col(col).has_nulls()).then(None)
                    .otherwise(pl.col(col).sum())
            )

        # For items with an fdc correlation consisting of a weighted sum
        # of multiple fdc items, there will be multiple rows for the same
        # waistline id. Group by and perform the weighted sum on the nutrients
        fdc_nutrients_fdc = [n + '_fdc' for n in fdc_nutrients]

        foods = foods.with_columns(
            pl.col(fdc_nutrients_fdc).mul(pl.col('coefficient'))
        ).group_by('id').agg(
            pl.exclude(fdc_nutrients_fdc).first(),
            *(
                # Sum aggregation, but propagates nulls instead of silently
                # returning 0
                null_sum(n_fdc).alias(n_fdc)
                for n_fdc in fdc_nutrients_fdc
            )
        )

        # Obtain a list of the columns that are used for scale_by
        fdc_correlations = fdc_correlations.collect()
        scaling_columns = fdc_correlations.select('scale_by').unique()
        scaling_columns = scaling_columns['scale_by']
        fdc_correlations = fdc_correlations.lazy()

        # Use .when.then on all the nutrient name columns so that
        # the one desired by scale_by is used to perform the scaling
        multiplier = pl
        for fdc_nut in scaling_columns:
            multiplier = (multiplier
                .when(pl.col('scale_by') == fdc_nut)
                .then(pl.col(fdc_nut).truediv(fdc_nut + '_fdc'))
            )

        foods = foods.with_columns(
            pl.col(fdc_nutrients)
            .fill_null(
                pl.col(fdc_nutrients_fdc).mul(multiplier)
            )
        ).drop(fdc_nutrients_fdc).drop(['scale_by','fdc_id', 'coefficient'])

        if not overwrite_existing_fdc:
            self.foods = foods
            return

        # Now overwrite any fdcId items currently in the data since Waistline
        # parses some nutrients incorrectly and we want to add our cross
        # referenced nutrients
        foods = foods.join(
            fdc_data.with_columns(pl.col('fdc_id').cast(pl.String)),
            left_on=(pl.col('barcode').str.strip_prefix('fdcId_'), 'is_fdc'),
            right_on=('fdc_id', pl.lit(True)),
            how='left', suffix='_fdc'
        )
        foods = foods.with_columns(
            pl.coalesce(
                pl.col(n + '_fdc')
                .mul(pl.col('calories')).truediv('calories_fdc'),
                pl.col(n)
            )
            for n in fdc_nutrients
        ).drop(fdc_nutrients).rename({
            n + '_fdc': n
            for n in fdc_nutrients
        })
        self.foods = foods
        self.fdc_population_performed = True

    # TODO: Allow matching on name instead
    # TODO: Separate into _read and _populate functions so that manual
    # nutrients spreadsheet can be re-outputted while retaining existing work
    def _load_and_populate_manual_nutrients(self):
        file_path = os.path.join(DATA_DIR, 'manual-waistline-nutrients.csv')
        if not os.path.exists(file_path):
            return
        foods = self.foods
        manual_nutrients_schema={
            'portion': pl.Float64,
            'unit': pl.String,
            #'name': pl.String,
            'id': pl.UInt16,
        }
        for nutrient in NUTRIENTS:
            manual_nutrients_schema[nutrient] = pl.Float64
        manual_nutrients = pl.read_csv(
            file_path,
            schema_overrides = manual_nutrients_schema,
        )
        man_nutrients = set(manual_nutrients.columns) & set(NUTRIENTS)
        manual_nutrients = manual_nutrients.lazy()
        foods = foods.join(manual_nutrients,on='id',how='left',suffix='_man')
        foods = foods.with_columns(
            pl.col(man_nutrients)
            .fill_null(
                pl.col([n + '_man' for n in man_nutrients])
                .mul(pl.col('portion').truediv('portion_man'))
            )
        ).drop([n + '_man' for n in man_nutrients])
        foods = foods.drop(['portion_man', 'unit_man'])
        self.foods = foods

    def _create_predictor(
        self, foods, y_nutrient, *x_nutrients,
        force_intercept=False, kind='linear', confidence=.6
    ):
        if x_nutrients == ('calories',):
            foods = foods.select(
                pl.col(y_nutrient).truediv('calories'),
            ).filter(
                pl.col(y_nutrient).is_not_null(),
            )
        else:
            foods = foods.select(
                pl.col(y_nutrient).truediv('calories'),
                pl.col(*x_nutrients).truediv('calories'),
            ).filter(
                pl.all_horizontal(pl.col(y_nutrient, *x_nutrients).is_not_null()),
            )

        if kind == 'log':
            foods = foods.filter(pl.col(y_nutrient) > 0).with_columns(
                pl.col(y_nutrient).log()
            )

        foods_np = foods.to_numpy()

        if len(foods_np) < len(x_nutrients)*4: # Not enough data
            return None


        if x_nutrients == ('calories',):
            avg_per_calorie = np.mean(foods_np)
            #print(y_nutrient, 'avg_per_calorie', avg_per_calorie)
            conf_adj = statistics.NormalDist().inv_cdf((confidence + 1)/2)
            err_per_calorie = np.std(foods_np)*conf_adj
            def _predictor(calories):
                calories = calories.struct.unnest()

                if kind == 'log':
                    y_pred = calories*np.exp(avg_per_calorie)
                    y_err = calories*(np.exp(avg_per_calorie+err_per_calorie)
                                      - np.exp(avg_per_calorie))
                else:
                    y_pred = calories*avg_per_calorie
                    y_err = calories*err_per_calorie

                return pl.DataFrame({
                    y_nutrient + '_pred_new': y_pred,
                    y_nutrient + '_err_new': y_err,
                }, schema={
                    y_nutrient + '_pred_new': pl.Float64,
                    y_nutrient + '_err_new': pl.Float64,
                }).to_struct()
            return _predictor

        # https://stackoverflow.com/a/26918329
        #y = np.array(y, dtype='float64')
        #X = np.array(X, dtype='float64')
        y = foods_np[:, 0]
        X = foods_np[:, 1:]
        # add bias term (intercept)
        if not force_intercept:
            X = np.column_stack((X, np.ones(X.shape[0])))
        beta_hat, residuals, rank, s = np.linalg.lstsq(X, y, rcond=None)

        # Estimate variance of residuals
        n, p = X.shape
        dof = n - p  # degrees of freedom
        #residual_sum_of_squares = np.sum((y - X @ beta_hat) ** 2)
        sigma_squared = residuals[0] / dof

        # Compute covariance matrix of beta_hat
        XTX_inv = np.linalg.inv(X.T @ X)

        def _predictor(x_vals):
            # Disable NaN and divide by 0 warnings
            with np.errstate(divide='ignore', invalid='ignore'):
                x_vals = x_vals.to_numpy()
                calories, x_vals = x_vals[:,0], x_vals[:,1:]
                x_vals = np.divide(x_vals.T, calories.T).T
                #x_vals = np.array(x_vals)
                #if x_vals.ndim == 1:
                #    x_vals = x_vals.reshape(-1)
                if x_vals.shape[1] + int(not force_intercept) != X.shape[1]:
                    raise ValueError(f"Expected {X.shape[1] - int(not force_intercept)} features, got {x_vals.shape[1]}")

                # add bias term
                if force_intercept:
                    x_with_bias = x_vals
                else:
                    x_with_bias = np.column_stack((x_vals, np.ones(x_vals.shape[0])))
                y_val = np.vecdot(beta_hat, x_with_bias)

                # Standard error of prediction
                se_pred = np.sqrt(sigma_squared * (np.vecdot(x_with_bias @ XTX_inv, x_with_bias) + 1))

                # t critical value for confidence
                t_val = scipy.stats.t.ppf((confidence + 1)/2, dof)
                error = t_val * se_pred

                if kind == 'log':
                    y_pred = np.multiply(np.exp(y_val.T), calories.T).T
                    y_err = (
                        np.multiply(np.exp(y_val.T + error.T), calories.T).T
                        - y_pred
                    )
                else:
                    y_pred = np.multiply(y_val.T, calories.T).T
                    y_err = np.multiply(error.T, calories.T).T

                return pl.DataFrame({
                    y_nutrient + '_pred_new': y_pred,
                    y_nutrient + '_err_new': y_err,
                }, schema={
                    y_nutrient + '_pred_new': pl.Float64,
                    y_nutrient + '_err_new': pl.Float64,
                }).to_struct()

        return _predictor


    def regression_imputation(self, nutrients, start_date=None, end_date=None):
        # Don't re-perform imputation on any nutrients that have already
        # had it done.
        nutrients = set(nutrients) - self.imputed_nutrients
        if len(nutrients) == 0:
            return

        # Improve performance by importing here since these aren't needed
        # elsewhere
        global np, scipy
        import numpy as np
        import scipy

        predictor_variable_sets = [
            ('saturated-fat', 'fat', 'fiber', 'protein', 'calcium', 'cholesterol', 'sugars', 'iron', 'potassium'),
            ('calories',)
        ]

        food_ids = filter_between_dates(self.food_diary, start_date, end_date)
        food_ids = food_ids.select(pl.col('id'))
        foods_filtered = self.foods.join(food_ids, on='id', how='semi')
        foods_filtered = foods_filtered.filter(
            pl.col('Supplement') == False,
            pl.col('calories') != 0,
        )

        self.food_diary, self.foods, foods_filtered = pl.collect_all(
            [self.food_diary, self.foods, foods_filtered]
        )
        self.food_diary = self.food_diary.lazy()
        self.foods = self.foods.lazy()
        foods = self.foods

        for nutrient in nutrients:
            predictors = []
            for variables in predictor_variable_sets:
                if nutrient in variables:
                    continue
                kind = NUTRIENT_DICT[nutrient]['predict'] or 'linear'
                predictor = self._create_predictor(
                    foods_filtered, nutrient, *variables,
                    kind = kind,
                    confidence = .6 if kind == 'linear' else .9,
                )
                if predictor is None:   # Not enough data
                    continue
                predictors.append((variables, predictor))

            if not predictors:
                continue

            foods = foods.with_columns(
                pl.lit(None).alias(nutrient + '_pred'),
                pl.lit(None).alias(nutrient + '_err'),
            )
            # Try all the predictors and select the one with the lowest error
            # which has all the input variables available
            err = nutrient + '_err'
            new_err = nutrient + '_err_new'
            pred = nutrient + '_pred'
            new_pred = nutrient + '_pred_new'
            err_col, new_err_col, pred_col, new_pred_col = map(pl.col, 
                [err, new_err, pred, new_pred]
            )
            for variables, predictor in predictors:
                if 'calories' in variables:
                    struct_series = pl.struct(variables)
                else:
                    struct_series = pl.struct(('calories',) + variables)
                foods = foods.with_columns(
                    struct_series.map_batches(
                        predictor,
                        return_dtype=pl.Struct({
                            nutrient + '_pred_new': pl.Float64,
                            nutrient + '_err_new': pl.Float64,
                        }),
                        is_elementwise = True,
                    ).struct.unnest()
                ).with_columns(
                    # Replace prediction if lower error or missing
                    pl.when(
                        pl.all_horizontal(pl.col(variables).is_not_null()),
                        (new_err_col < err_col) | err_col.is_null()
                    ).then(new_pred_col).otherwise(pred_col).alias(pred),
                    # Replace prediction error if lower error or missing
                    pl.when(
                        pl.all_horizontal(pl.col(variables).is_not_null()),
                        (new_err_col < err_col) | err_col.is_null()
                    ).then(new_err_col).otherwise(err_col).alias(err),
                ).drop(new_err, new_pred)

            # If nutrient value is available, zero out the error and set
            # prediction to that value
            # Or if it's a supplement, which we don't want the predictor run on
            foods = foods.with_columns(
                pl.when(
                    pl.col(nutrient).is_not_null()
                    | (pl.col('Supplement') == True)
                    | (pl.col('calories') == 0)
                )
                .then(0).otherwise(err_col).alias(err),
                pl.when(
                    pl.col(nutrient).is_not_null()
                    | (pl.col('Supplement') == True)
                    | (pl.col('calories') == 0)
                )
                .then(pl.col(nutrient)).otherwise(pred_col).alias(pred),
            )
        self.foods = foods.collect().lazy()
        self.imputed_nutrients.update(nutrients)

    # TODO: Use sumsq on quick add
    def _moving_avg_nutrient_bounds(self, df, nutrients, window_size=10):
        # Add missing columns
        #df.with_columns(*(pl.col(nutrient) for nutrient in nutrients))

        df = df.collect()
        pred_nutrients = [nut for nut in nutrients
                          if nut + '_pred' in df.columns]
        ids = df.unique('id')['id']

        # For nutrients that don't have predictors, calculate a regular
        # rolling average
        unpredicted_nutrients = set(nutrients) - set(pred_nutrients)
        unpredicted_avg_df = df.group_by('date').agg(
            pl.col(nut).fill_null(strategy='zero').sum()
            for nut in unpredicted_nutrients
        ).select(
            [pl.col('date')]
            + 
            [
                pl.col(nut).rolling_mean_by(
                    'date', window_size=f'{window_size}d', closed='left'
                ).alias(nut + '_avg')
                for nut in unpredicted_nutrients
            ]
        ).lazy()

        df = df.lazy()

        window_denominator = df.select(
            pl.col('date')
        ).unique('date').sort('date').with_columns(
            denominator = pl.lit(1)
        ).group_by_dynamic(
            'date', every='1d', period=str(window_size) + 'd'
        ).agg(
            pl.sum('denominator')
        ).lazy()

        if False: # Broken
            df = df.group_by_dynamic(
                'date',
                every = '1d',
                period = str(window_size) + 'd',
                group_by = 'id',
            # Create partial sums for each 10 day period separately
            # for each food. For each date, each food id gets its own
            # row with that same date
            ).agg(
                partial
                for nut in pred_nutrients
                for partial in [
                    pl.sum(nut),
                    pl.sum(nut + '_pred'),
                    pl.sum(nut + '_err'),
                ]
            )

        if True: # Temporary shim
            #ids = df.unique('id')['id']
            dfs_by_id = []
            df = df.sort('date')
            for id_ in ids:
                df_for_id = df.filter(pl.col('id') == id_).group_by_dynamic(
                    'date',
                    every = '1d',
                    period = f'{window_size}d',
                    offset = f'-{window_size - 1}d',
                ).agg(
                    [pl.col('id').first()]
                    +
                    [
                        partial
                        for nut in pred_nutrients
                        for partial in [
                            pl.sum(nut),
                            pl.sum(nut + '_pred'),
                            pl.sum(nut + '_err'),
                        ]
                    ]
                )
                dfs_by_id.append(df_for_id)
            df = pl.concat(dfs_by_id).join(df, on='date', how='semi')

        #df = df.lazy()

        # Now for each date (which is its own 10-day partial sum) 
        # sum over the partial sums across the different food ids
        # using squared sum for the errors
        df = df.group_by('date', maintain_order=True).agg(
            aggregation
            for nut in pred_nutrients
            for aggregation in [
                pl.sum(nut),
                pl.sum(nut + '_pred'),
                pl.col(nut + '_err').pow(2).sum().sqrt(),
            ]
        ).join(window_denominator, on='date', how='left').with_columns(
            division
            for nut in pred_nutrients
            for division in [
                pl.col(nut).truediv(pl.col('denominator')),
                pl.col(nut + '_pred').truediv(pl.col('denominator')),
                pl.col(nut + '_err').truediv(pl.col('denominator')),
            ]
        ).with_columns(
            (pl.col(nut + '_err') + pl.col(nut + '_pred')).alias(nut + '_max')
            for nut in pred_nutrients
        ).drop(
            nut + '_err'
            for nut in pred_nutrients
        ).drop('denominator').rename(
            {nut: nut + '_min' for nut in pred_nutrients}
        )
        df = df.join(unpredicted_avg_df, on='date', how='full', coalesce=True)

        return df

    def output_plots(
        self, nutrients=[], start_date=None, end_date=None, window_size=10
    ):
        nutrients = check_nutrient_args(nutrients)
        import_plotting()
        self.populate_from_fdc()

        if not nutrients: # Plot all configured nutrients
            nutrients = (
                NUTRIENT_TABLE.filter(pl.col('plot') == True)
                .select('nutrient')['nutrient']
            )

        print('Imputation: Performing regression imputation...')
        self.regression_imputation(
            [n for n in nutrients if NUTRIENT_DICT[n]['predict']],
            start_date=start_date
        )
        print('Imputation: Done.')
        self.join_food_diary()

        folder_name = 'nutrient_plots_' + os.path.splitext(WAISTLINE_FILE)[0]
        output_folder = os.path.join(PLOT_OUTPUT_DIR, folder_name)
        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        df = self.food_diary_joined
        df = filter_between_dates(df, start_date, end_date)
        nut_bound_df = self._moving_avg_nutrient_bounds(
            df, nutrients, window_size=window_size
        )
        # Start with basic daily nutrient totals
        df = df.group_by('date', maintain_order=True).agg(
            pl.col(nut).fill_null(strategy='zero').sum()
            for nut in nutrients
        )
        # Now include the bounded moving averages
        df = df.join(nut_bound_df, on='date', how='left')

        df = df.collect()

        # Clipping so plot scale is not messed up by supplement megadoses
        for nutrient in nutrients:
            rda = NUTRIENT_DICT[nutrient]['rda']
            target = NUTRIENT_DICT[nutrient]['target']
            #df = df.with_columns(
            #    (pl.col(nutrient).rolling_mean_by('date', window_size='10d')
            #    .alias(nutrient + '_avg')
            #    )
            #)
            if nutrient+ '_min' in df:
                avg_min = df[nutrient + '_min'].median()
            else:
                avg_min = df[nutrient + '_avg'].median()

            intake_str = f'Median intake for {nutrient}: ' \
                         f'{avg_min:.2f} {NUTRIENT_DICT[nutrient]["unit"]}'
            if target or rda:
                lim = max(min(4*avg_min, 4*(target or rda)), target or rda)
                intake_str += f' vs rda: {rda:.2f}'
                if target:
                    intake_str += f' target: {target:.2f}'
            else:
                lim = 4*avg_min

            print(intake_str)
            df = df.with_columns(
                cs.matches(r'^' + nutrient + r'($|_|\-)')
                    .clip(upper_bound=lim),
                (pl.col(nutrient) > lim).alias(nutrient + '_clipped'),
                #pl.col(nutrient + '_avg').clip(upper_bound=4*rda),
            )


        pd_df = pd.DataFrame(df.iter_rows(named=True))
        print(f'Outputting to {output_folder}')
        # Suppress plotnine warning about "Missing rows of data"
        import warnings
        warnings.filterwarnings('ignore')
        for nutrient in nutrients:
            print(f'Outputting plot for {nutrient}')
            nut_info = NUTRIENT_DICT[nutrient]
            y_label = f"{nut_info['name']} ({nut_info['unit']})"
               
            g = (
                plt.ggplot(
                    pd_df,
                )
                + plt.geom_line(plt.aes('date',nutrient),color='gray', group=1)
                + plt.theme(
                    axis_text_x = plt.element_text(angle = 90),
                    legend_position = 'none',
                    panel_grid_minor_y=plt.element_line(
                        color='gray', linetype='dashed', alpha=0.5
                    ),
                )                
                + plt.labs(x = "Date", y = y_label)
            )
            if nutrient + '_pred' in df.columns:
                g += plt.geom_line(plt.aes('date', nutrient + '_min'),
                                   group=1, linetype='dashed', color='red')
                g += plt.geom_line(plt.aes('date', nutrient + '_pred'),
                                   group=1, linetype='solid', color='red')
                g += plt.geom_line(plt.aes('date', nutrient + '_max'),
                                   group=1, linetype='dashed', color='red')
            else:
                g += plt.geom_line(plt.aes('date', nutrient + '_avg'),
                                   group=1, linetype='solid', color='red')
            if nut_info['rda'] or nut_info['target']:
                g += plt.geom_point(
                    plt.aes('date', nutrient, shape=nutrient + '_clipped'),
                    color='gray'
                )
                if nut_info['rda']:
                    g += plt.geom_hline(yintercept=nut_info['rda'])
                if nut_info['target']:
                    g += plt.geom_hline(yintercept=nut_info['target'])
                g += plt.scale_shape_manual(values=[None, '^'])

            g = date_scale(g, num_days=len(df), scale_figure=True)
            g.save(os.path.join(
                output_folder, nut_info['name'] + ' By Day.png'
            ), verbose=False)

    def top_missing_foods(self, nutrients, start_date=None, end_date=None):
        nutrients = check_nutrient_args(nutrients)
        self.populate_from_fdc()
        self.regression_imputation(nutrients, start_date, end_date)
        self.join_food_diary()
        diary = filter_between_dates(
            self.food_diary_joined, start_date, end_date
        )
        diary = diary.filter(pl.col('Supplement') == False)
        diary = diary.select(
            'id', 'name', 'barcode', 'is_fdc', 'date',
            pl.col(nutrients),
            pl.col(n + '_pred' for n in nutrients),
            pl.col(n + '_err' for n in nutrients),
        ).collect()
        if start_date is None:
            start_date = diary.select(pl.min('date'))['date'][0]
        if end_date is None:
            end_date = diary.select(pl.max('date'))['date'][0]
        num_days = (end_date - start_date).days
        for nutrient in nutrients:
            print(nutrient)
            df = diary.select(
                'id', 'name', 'barcode', 'is_fdc', nutrient,
                nutrient + '_pred', nutrient + '_err'
            ).filter(
                pl.col(nutrient).is_null()
            ).group_by(
                'id'
            ).agg(
                pl.col('name').first(),
                pl.col('barcode').first(),
                pl.col('is_fdc').first(),
                pl.len().alias('count'),
                pl.col(nutrient + '_pred').sum().truediv(num_days),
                pl.col(nutrient + '_err').sum().truediv(num_days),
            ).join(
                self.fdc_correlations_raw.select(
                    'waistline_id', 'fdc_id'
                ).collect(),
                left_on='id', right_on='waistline_id', how='left'
            # if the item itself is an fdc item, put its id in fdc_id column
            ).with_columns(
                pl.col('fdc_id').fill_null(
                    pl.when(pl.col('is_fdc') == True)
                    .then(pl.col('barcode').str.strip_prefix('fdcId_'))
                )
            ).drop('barcode', 'is_fdc').sort('count', descending=True)
            with pl.Config(tbl_rows=100):
                print(df)
            print()

    def search_food_by_name(self, name):
        name = name.lower()
        with pl.Config(tbl_rows=100):
            print(
                self.foods
                .filter(pl.col('name').str.to_lowercase().str.contains(name))
                .select(
                    pl.col('name'),
                    pl.col('unit'),
                    pl.col('id'),
                ).collect()
            )

    def collect(self):
        self.foods = self.foods.collect().lazy()
        self.food_diary = self.food_diary.collect().lazy()

    def red_flags(self, start_date=None, end_date=None):
        if self.fdc_population_performed:
            self.load() # Don't want fdc nutrients populated for this operation
        self.join_food_diary()
        df = filter_between_dates(self.food_diary_joined, start_date, end_date)
        df = df.filter(pl.col('Supplement') != True, pl.col('is_fdc') == False)
        df = df.collect()

        print('Food entries with nutrients higher than 2x the RDA:')
        or_chain = False
        rda_nutrients = []
        for nutrient, n_info in NUTRIENT_DICT.items():
            if not n_info['rda']:
                continue
            or_chain = or_chain | (pl.col(nutrient) > 2*n_info['rda'])
            rda_nutrients.append(nutrient)
        over_rda = df.filter(or_chain).unique('id')
        for row in over_rda.iter_rows(named=True):
            print(f"\t{row['name']} (id {row['id']}) "
                  f"(barcode {row['barcode']})")
            print(f"\t\t{row['date']} - {row['quantity']} x {row['portion']} "
                  f"{row['unit']}")
            for nutrient in rda_nutrients:
                rda = NUTRIENT_DICT[nutrient]['rda']
                if not row[nutrient]:
                    continue
                if row[nutrient] > 2*rda:
                    print(f"\t\t{nutrient} is {row[nutrient]/rda:.1f}X "
                          f"the RDA")

        print('If these are supplements, make sure to add the Supplement '
              'category to them')
        print()
        print('Foods that had rarely labeled nutrients set to 0:')
        rarely_reported = [
            'vitamin-b6',
            'vitamin-b3',
            'vitamin-b9',
            'vitamin-b1',
            'vitamin-b2',
            'vitamin-b12',
            'vitamin-e',
            'vitamin-k',
            'phosphorus',
            'copper',
            'selenium',
        ]
        zeroed = df.filter(
            pl.any_horizontal(pl.col(rarely_reported) == 0),
            pl.all_horizontal(pl.col(rarely_reported).fill_null(0) == 0),
        ).unique('id')
        for row in zeroed.iter_rows(named=True):
            print(f"\t{row['name']} (id {row['id']}) "
                  f"(barcode {row['barcode']})")

        print('If these are supplements, make sure to add the Supplement '
              'category to them')
        print()

        self.retired_fdc_ids()

    def top_foods_for_nutrients(self, nutrients,start_date=None,end_date=None):
        nutrients = check_nutrient_args(nutrients)
        self.populate_from_fdc()
        self.join_food_diary()
        with pl.Config(tbl_rows=30):
            df = filter_between_dates(wl.food_diary_joined, start_date, end_date)
            df = df.collect()
            for nutrient in nutrients:
                print(f'Top foods for {nutrient}:')
                df = df.filter(pl.col(nutrient).is_not_null()).sort(
                    pl.col(nutrient), descending=True
                ).group_by('id').agg(
                    pl.all().first()
                ).select('date', 'id', nutrient, 'name', 'brand', 'quantity',
                         'portion', 'unit').sort(nutrient, descending=True)
                print(df[0:30])

    def supplements(self):
        with pl.Config(tbl_rows=100):
            print(self.foods.filter(pl.col('Supplement') == True).select(
                    pl.col('name'),
                    pl.col('unit'),
                    pl.col('id'),
                ).collect()
            )

def import_plotting():
    # These are very slow to import, so only import if needed
    global plt, plot_layout, plot_annotation, pd
    global ideal_date_figure_width, date_scale
    print('Importing plotting modules...', end='')
    import plotnine as plt
    from plotnine.composition import plot_layout, plot_annotation
    import pandas as pd
    from .plt_util import ideal_date_figure_width, date_scale
    print('Done.')
    plt.theme_set(plt.theme_bw())

fdc = USDAFDCData()
wl = WaistlineData(
    os.path.join(DATA_DIR, WAISTLINE_FILE),
    previous_modifications = WAISTLINE_MODIFICATIONS,
)
