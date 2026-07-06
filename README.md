# Nutriplot - Micronutrient Intake Calculation from Food Tracking Apps

![Nutriplot example](docs/plot_example.png)

Nutriplot is an analysis tool written in Python + Polars that allows you to calculate and plot your intake of any kind of nutrient from food diary apps. Currently, the only app supported is the open source [Waistline](https://github.com/davidhealey/waistline) app, but this will be expanded over time.

When a food item does not contain the desired nutrient data (such as a packaged item with just the standard food label data), two strategies are used:

1. For frequently consumed items: pull data from an equivalent USDA Food Data Central (FDC) item. For this to work, a correlation spreadsheet is generated and the user fills it out specifying for their top food items what the appropriate FDC ID is to pull data from.

2. For the remaining "long-tail" of items that have only been consumed a few times that would be too burdensome to fill in FDC ID correlations for, the tool will set up a linear or linear-log regression model to predict the nutrient value from the other nutrient values which are available on standard food labels (or even just the typical per-calorie value if only calories are available). An uncertainty will also be calculated and included as error bars in the plots. The user can continue filling in correlations until this uncertainty is low enough for their purposes.

The tool also supports calculating intakes for custom nutrients that rarely appear in food databases, such as vitamin-b7 (biotin), molybdenum, or even oxalates. As long as sufficient data exists in the literature for the nutrient, Nutriplot can be used to calculate your intake. This also works using a user-filled spreadsheet that lists the correlated FDC food items in order of usage (so if you have multiple food items that are correlated to the same FDC food item, the data is filled in once and propagated to all of them).

Once this is done, plots are automatically generated and outputted to a directory. This can be done in bulk for all nutrients.

This tool requires basic knowledge of installation and usage of the Python programming language, and is thus only recommended for computer savvy users at this time. As a basic word of advice, all commands need to be typed exactly as shown, including spaces and punctuation.

# Features

* Free and open source software (FOSS) under the GNU GPLv3
* Nutrient plotting with moving averages
* Predict missing nutrient data using linear or linear-log regression
* Support for custom nutrients
* Set custom nutrient targets
* Fully offline - Uses a local copy of the USDA FDC database. No network requests or API keys necessary.
* Automatic cross-filling of nutrients from FDC items with the same food code or name
* Automatically detects and upgrades outdated FDC IDs or NDB codes in the food app
* Repopulates any incorrect FDC data in the food app data
* Automatic red flag checks for incorrect data in the food app

# Installation

If you have `uv` installed, it is recommended to use that. Otherwise, follow these instructions:

1. Download: you can download the zip of the repository and unzip it somewhere. If you have git, use git clone.

2. [Install Python](https://wiki.python.org/moin/BeginnersGuide/Download). If using the installer, ensure the box to install pip is checked.

3. Open a terminal and cd to the nutriplot directory. Create a virtual environment using the following commands, and then install dependencies

    Windows: `python -m venv .venv`

    MacOS/Linux: `python3 -m venv .venv`

4. Install dependencies using pip 

    Windows:

    `.\activate.bat` (Alternatively, `.venv\Scripts\activate`)

    `python -m pip install -r requirements.txt`

    MacOS/Linux:

    `source activate` (Alternatively, `source .venv/bin/activate`)

    `python3 -m pip install -r requirements.txt`

    Note: The requirements.txt file specifies exact version numbers which are likely out of date by the time you install them. This is to protect from [supply chain attacks](https://github.com/lirantal/pypi-security-best-practices). If you run into dependency issues, please open an issue. The actual top level dependencies are listed in the pyproject.toml file for manual installation. You may need to use custom or older versions of packages such as numpy or polars-runtime if you have an older CPU.

5. Download the FDC data from the releases page. Add the files `food.parquet` and `food_nutrient.parquet` into the data directory. Alternatively, you can download and unzip the entire FDC data from [here](https://fdc.nal.usda.gov/download-datasets) and drop a directory starting with the name "FoodData_Central" into the data folder, or place it somewhere else on your computer and create the user_config.py file and specify the folder path with the USDA_CSV_DIR variable.

# Usage

1. Export your waistline database. The easiest way to do this is to "Share Backup File" in Import/Export options and send it to your computer using the [LocalSend](https://localsend.org/) app. You can rename the file to add the date afterwards e.g. `waistline_export-6-28-26.json`. Then drop the file into the data directory. The filename must start with `waistline_export` to be detected by Nutriplot.

2. Open a terminal and activate dependencies using `.\activate.bat` (Windows) or `source activate` (MacOS/Linux)

3. Run `python -i main.py`

4. The `wl` object contains the waistline database. To setup FDC ID correlations, run `wl.output_fdc_correlation_worksheet()`. If you have a long history of waistline data and want to focus on a more recent time period, specify a start date as follows: `wl.output_fdc_correlation_worksheet(start_date=dt.date(2026,3,16))`. After running this command, the file `fdc-correlations-worksheet.csv` will appear in the data directory. It looks something like this:

    ![Blank FDC Correlations Spreadsheet](docs/fdc-correlations-blank.png)

5. For each food item, search the [USDA FDC Database](https://fdc.nal.usda.gov/) for the closest matching food. Input the FDC ID of the food. Use only foundation, SR Legacy, or FNDDS foods (do not use experimental or branded items). If a food is made up of multiple ingredients, you can specify a weighted sum of multiple fdc ids using the syntax `coefficient1*fdc_id1 + coefficient2*fdc_id2 + ...` . Only the relative ratios of the coefficients matters. The `predict_ingredient_coefficients` function can be used to assist in calculating the coefficients for simple combinations. See more info below.

    The function `fdc.search` can be used for quicker searching of fdc, though it is currently a dumber search than the fdc website. Example: `fdc.search('orange juice')`. See documentation below.

    The scale_by column is optional. By default the FDC data is scaled to match calories of the waistline item before data is copied to it. For some foods, this doesn't work well. You can specify an alternative nutrient to use for scaling. For instance, beef products vary in fat content, which greatly affects the calorie content but not the nutritional content, so you may want to scale these by `protein`. And you may want to scale wheat products that may have added sugar by the `potassium` content since that will be a marker for the actual wheat content. It is best to choose nutrients that have more significant figures, so for example `iron` is only appropriate for scaling of beef products if the nutrition label reports it to two significant figures.

    Fill in fdc ids until you get most of the high count items. Once you are finished, it should look something like this:

    ![Filled FDC Correlations Spreadsheet](docs/fdc-correlations-filled.png)

6. Save the file and rename it to `fdc_correlations.csv` so it will be read by Nutriplot. Type `exit()` and then `python -i main.py` to reload Nutriplot. If you run `wl.output_fdc_correlation_worksheet()` again, it will keep the correlations you already entered and will also populate the fdc_names column so you can audit the appropriateness of the correlations later.

7. Type `wl.output_plots()`. This will create plots of all nutrients supported by Nutriplot. The plots will be outputted to a new folder in the `plots` directory with the same name as your waistline database file.

    Once the plots are generated, you've gotten the proof of concept for using the software. On your first try, the plots will probably be extremely off-scale and have very high error bars, and in general should not be trusted. This is to be expected since there are likely numerous mistakes in the public food label databases (such as OpenFoodFacts) that have been propagated into your food diary. Any unlabeled supplements in your food diary will also confuse the regression prediction model. You may also need to add more fdc id correlations to reduce the uncertainty. The next sections describe the steps for data cleaning and further iteration to reduce the errors bars, as well as details on how to read the plots.

    The `window_size` option can be used to adjust the moving average period: e.g.

    ```wl.output_plots(start_date=dt.date(2026,3,1), window_size=5)```

## Reading the plots

![Plot Elements](docs/plot-elements.png)

The solid red lines indicates the 10-day moving average of the nominal prediction, i.e., the sum total of all known intakes of the nutrient plus the predicted values for any foods lacking data for that nutrient. If prediction is disabled or there is not enough data to perform it for the nutrient, then this solid red line will instead just be the moving average of the minimum known intake.

The bottom dashed red line is a 10-day moving average of only the known intake of the nutrient, not including anything from the regression model. This is what you want to take most seriously.

The top dashed red line is a 10-day moving average of the maximum predicted intake, based on the known intake plus the predicted values for foods lacking data, plus the uncertainty predicted by the regression model. There is some sophistication here: because random errors will tend to cancel out (i.e., some foods may be overestimated, but others underestimated), the uncertainty consists of the root sum square of the total error for each unique food id over that period.

The gray line is simply the daily known intake, with nothing fancy. Whenever there is a triangle pointing up, that means the intake for that day exceeded the scale of the plot. All other lines are similarly clipped to the maximum scale of the plot. In this specific example, I took some biotin megadoses (don't do that), which results in the moving average also exceeding the maximum scale as soon as the moving average window includes those days.

The bottom solid line is the United States RDA for that nutrient, for a 19–50 year old male. If this does not describe you, then you need to customize the nutrient rda/targets as described later.

The top solid line is the custom target you have set for that nutrient, also described later.

The scale of the plot is currently determined by the median intake of the nutrient and/or the rda or the custom target.

## Data Cleaning

Type `wl.red_flags()`. This will search for a few common problems in food data. The first problem identified is unusually high levels of a certain nutrient (by comparing them against the rda). Sometimes this isn't an error (some foods really just are outliers, or maybe the food was fortified). But usually it indicates a data entry error, so you should verify each of these foods against the food label. I recommend checking the entire food label since someone who makes one mistake often makes other mistakes too. If the food looks fine, check the date reported and make sure you didn't accidentally input a very high quantity of the food.

The second error is foods that have had a bunch of nutrients that are not reported on the food label wrongly set to zero. Some contributors to OpenFoodFacts have an unfortunate compulsion to fill in every available field even when there is no data. This creates two problems for Nutriplot: first, it will train the regression model to falsely infer that certain types of foods have zero of that nutrient. Second, it will result in the uncertainty being understated. For all of these foods, check the entire label and delete the zero value if the label does not report the value for that nutrient or claim it is an insignificant source of it.

Some of the foods flagged by either of these checks may be supplements you have taken. Create a category called `Supplement` (case sensitive) in waistline and add all of these foods to that category. This is important because it means that food item will be excluded from the regression predictor, so it will not confuse the regression nor result in predictions being run on the supplement. Otherwise the regression model will believe that some foods are out there with 100X the RDA of biotin and inflate the error bars accordingly.

## Reducing the Uncertainty

Suppose you've cleaned the data, but the uncertainty is still unacceptably high and you cannot tell if you are meeting the rda or not.

Type `wl.print_top_missing_foods('vitamin-b7')` for whichever nutrient you want to improve (this also supports the start_date and end_date parameters if you care about a specific period). Find a list of valid nutrients in the file `nutrient-table.csv`. A table is printed like the following:

```>>> wl.top_missing_foods('vitamin-b7')
vitamin-b7
shape: (978, 6)
┌──────┬─────────────────────────────────┬───────┬─────────────────┬────────────────┬─────────┐
│ id   ┆ name                            ┆ count ┆ vitamin-b7_pred ┆ vitamin-b7_err ┆ fdc_id  │
│ ---  ┆ ---                             ┆ ---   ┆ ---             ┆ ---            ┆ ---     │
│ u16  ┆ str                             ┆ u64   ┆ f64             ┆ f64            ┆ str     │
╞══════╪═════════════════════════════════╪═══════╪═════════════════╪════════════════╪═════════╡
│ 1543 ┆ Total Blackout                  ┆ 200   ┆ 0.082448        ┆ 0.388608       ┆ 167568  │
│ 23   ┆ Banana, raw                     ┆ 128   ┆ 0.213742        ┆ 0.278912       ┆ 2709224 │
│ 1420 ┆ Premium bacon thick cut         ┆ 125   ┆ 0.303873        ┆ 0.619027       ┆ null    │
│ 26   ┆ Quick Add                       ┆ 104   ┆ 0.157817        ┆ 0.321493       ┆ null    │
│ 1535 ┆ Nature s path kamut khorasan w… ┆ 98    ┆ 0.049318        ┆ 0.087132       ┆ 168890  │
│ 30   ┆ Medium Potatoes, russet, flesh… ┆ 97    ┆ 0.578448        ┆ 0.225995       ┆ 170027  │
│ 1180 ┆ Beef sausage bites              ┆ 95    ┆ 0.194008        ┆ 0.395218       ┆ null    │
│ 1554 ┆ Fully Cooked Sausage            ┆ 91    ┆ 0.25638         ┆ 0.402862       ┆ 2706191 │
│ 1540 ┆ Purely O's Cereal               ┆ 85    ┆ 0.045289        ┆ 0.225486       ┆ 2708465 │
```
The fdc_id column gives you the fdc_id from your correlation sheet.

One strategy is to look for items that are missing fdc ids (null) and go fill those in. This will decrease the uncertainty for both this nutrient and pretty much all other nutrients as well.

If this is a nutrient that rarely appears in databases, you can instead go through the literature to figure out what the value should be for particular fdc items and put that in the manual fdc nutrients spreadsheet (covered later). Indeed, vitamin-b7 (biotin), is one such example.

The `_pred` column is the average predicted value of that nutrient per day. Similarly, the `_err` column is the average predicted +/- uncertainty per day. So these are very long term averages and give a sense of how much improvement is left to be gained in the uncertainty. In this specific example, there is little further improvement possible without a great deal of effort since for vitamin-b7 the RDA is 30 mcg and the CMJ RDA is 150 mcg, whereas these errors are around 0.1 - 0.4 mcg. You should still think critically about whether the regression model is likely performing accurately. The best approach is to look at a list of the _top_ sources for a nutrient and make sure you've populated all of those food types. That way, you know that whatever is left must be small.

If you see a lot of negative values in the prediction, then the regression model is performing very poorly and shouldn't be trusted. You should find real values for anything with large negative predictions to improve the model. This could also mean there is an outlier food and/or that linear prediction is not appropriate for this nutrient and that the linear-log predictor should be used instead. This is configured in the nutrient-table.csv file. See the section on customizing nutrients for more info.

## Manual Nutrients

To manually specify the value for a nutrient, run the following:

`wl.output_manual_fdc_nutrients_worksheet('vitamin-b7')`

You can also specify multiple nutrients like such:

`wl.output_manual_fdc_nutrients_worksheet(['vitamin-k1', 'vitamin-k2'])`

This will output a spreadsheet called `manual-fdc-nutrients-worksheet.csv` to the `data` directory, containing fdc items in order of how many times they or a food they're correlated to appear in the food diary:

![Manual FDC Nutrients Spreadsheet](docs/manual-fdc-nutrients-blank.png)

If values are already known, they will be populated for reference. It is recommended to make notes columns so you know where you pulled the values from (note: column names must be unique), as such:

![Filled Manual FDC Nutrients Spreadsheet](docs/manual-fdc-nutrients-filled.png)

The notes columns will be ignored by Nutriplot. Once you are done, to allow the file to be recognized for reading by Nutriplot and prevent it from being overwritten, save the file with the name `manual-fdc-nutrients-xxxx` where `xxx` is the name of the nutrient. You can have multiple of these spreadsheets for different nutrients.

Nutriplot will propagate these values both to the fdc item itself as well as any waistline food items that you have correlated to that fdc item. They will also be used to train the regression model.

## Customizing Nutrients

The definitions of the nutrients are given in the file `nutrient-table.csv`. If you want to make customizations, copy the file into the `data` directory and make the changes there.

The `plot` column can be set to TRUE/FALSE to enable or disable plotting that nutrient by default. You can set custom nutrient targets using the `target` column. Chris Masterjohn's [nutrient targets](https://chrismasterjohnphd.substack.com/p/nutrient-targets) are recommended as a starting point.

To add custom nutrients, make sure to fill in the `nutrient`, `name`, `plot` and `unit` columns. The remaining columns are optional. If you want the predictor run on the nutrient, set predict to `linear` or `log`. If the nutrient exists in FDC and you want to pull data for it, set the `from_fdc` column. This column uses the fdc `nutrient_id`. A full list of nutrient ids can be found in the file `docs/fdc_nutrients.csv`. Note that many nutrients are never used or used only a few times in fdc and are thus not worth pulling from. The `count` column has been provided giving the number of times this nutrient appears in `sr_legacy`, `fndds` or `foundation` foods.

You can add multiple fdc `nutrient_id` codes together and even scale them (which can be used for unit conversion or bioavailability adjustments).

After you add a custom nutrient, you must delete the file `data/fdc_foods_pivoted.parquet` so it will be regenerated the next time Nutriplot is run.

## Regression Details

The regression model is only performed on foods that appear in the diary in the date range under consideration, rather than being run on the entire FDC database or the entire waistline food database. The idea here is that the long tail of food items are usually similar for a given person to the frequently consumed food items.

Before creating the regression model, anything categorized as a Supplement or with zero calories is filtered out. The dependent (being predicted) and independent (used to predict the target) nutrients are then all divided by the calorie content of the food to get the amount of nutrient per calorie. If the prediction is set to `log`, then anything with zero of the target nutrient is filtered out and then the natural logarithm is taken (only for the target nutrient). Least squares regression is then performed to obtain the intercept, which is the baseline amount of nutrient per calorie, plus the coefficients, which adjust that baseline amount depending on the independent nutrients.

If the independent nutrients are unavailable, it will fall back to simply computing the intercept only, so the amount of nutrient per calorie together with a standard deviation, adjusted for the statistical confidence factor.

After running the predictor, if the prediction is `log`, the exponential is performed.

A confidence of 60% is used for the linear predictor, and 90% for the log predictor. These are arbitrary and probably not optimal choices, and perhaps the log predictor should be used for everything. Or perhaps a more sophisticated distribution such as a beta or gamma distribution is appropriate. This is still being tinkered with. Input from those knowledgable in statistics and/or nutrition is appreciated.

## Available Functions

TODO: Complete this section

### wl.top_missing_foods
```
wl.top_missing_foods(self, nutrients, start_date=None, end_date=None)
```

Shows the foods that are missing data for the requested nutrient(s). Sorted by the number of instances the food is used in the food diary.

### wl.top_foods_for_nutrient

```
wl.top_foods_for_nutrients(self, nutrients, start_date=None, end_date=None)
```

Shows the diary entries with the highest intakes for the requested nutrient(s)

### wl.predict_ingredient_coefficients

```
wl.predict_ingredient_coefficients(
    waistline_id,
    fdc_ids,
    predictors = (
        'calories', 'saturated-fat', 'fat', 'fiber', 'protein', 'calcium',
        'cholesterol', 'sugars', 'iron', 'potassium'
    )
)
```

Outputs the coefficients along with a comparison of the nutrients before and
after scaling of both fdc foods along with the target waistline food.

Example usage: Determining the ratio of dried beef vs liver for a beef + liver jerky snack which reports vitamin A. Since vitamin A is very high in liver but low in beef, the vitamin A content can be used to directly estimate the amount of liver in the snack. Therefore, we want to override the default predictors to include `vitamin-a`. 

```
>>> wl.predict_ingredient_coefficients(1849, [167536, 2706153],
    predictors = (
        'calories', 'saturated-fat', 'fat', 'fiber', 'protein', 'calcium',
        'cholesterol', 'sugars', 'iron', 'potassium', 'vitamin-a'
    )
)
Coefficients: [0.24887993 0.07031268]
```

This gives results close to the manually calculated result of [0.30, 0.07]

This function is only usable if the ingredients have at least one nutrient with a large difference between them and the nutrition label reports it with enough significant figures. It is not usable with more than 2 or 3 ingredients.

## Manual Queries

The following dataframes are provided, which can be used to construct manual SQL-like queries using [Polars](https://docs.pola.rs/user-guide/getting-started/) syntax. Consult the source code for column names.
```
wl.foods, wl.food_diary, wl.food_diary_joined, fdc.fdc_foods
```

# Contributing

See the [CONTRIBUTING.md](CONTRIBUTING.md) file.

# License

This project is licensed under the [GNU GPLv3](LICENSE.md) or any later version.
