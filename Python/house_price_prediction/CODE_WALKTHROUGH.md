# Training workflow walkthrough

`train.py` implements a regression workflow from raw listing fields to a two-column submission.

## 1. Read the inputs

The script reads the labeled listing file from the repository and reads the test, average-rent, and city-centre-distance files from `Downloads`. Rent and distance are joined through a normalized locality name. The implausible 800,000 rent value is capped before it reaches the model.

## 2. Build housing features

`parse_total_sqft` converts area strings into square feet. It handles ranges by taking their midpoint, dimensions by multiplying the two sides, and square meters, yards, and acres by converting them to square feet. `add_features` extracts bedroom count, makes area and bathroom ratios, and parses availability into ready-to-move, year, and month features.

The same feature function runs for train and test. It also normalizes area type, locality, and society labels, and creates indicators for the supplemental rent and distance data.

## 3. Encode local price patterns safely

The model benefits from knowing typical price levels and price-per-square-foot rates around a locality and within a locality-bedroom group. `add_cross_fitted_target_encodings` makes smoothed averages from the training prices. For each training fold, it calculates encodings from the other folds and applies them to the held-out fold. This prevents a row's own price from appearing in its encoded feature. Validation and test encodings use only the corresponding fit partition's known prices.

## 4. Train a regression model

`build_model` combines median imputation, one-hot encoding, and `XGBRegressor`. Two tuned gradient-boosted tree regressors are averaged into a 50/50 ensemble. They learn continuous price values using squared-error regression. A fixed 20% split measures RMSE in lakh rupees. After validation, both models are refit on all labeled listings.

## 5. Handle repeated listings and write the submission

If a test listing has the same non-ID attributes as a labeled listing, the script uses the average observed price for that exact listing. Other test rows use the regression model's prediction. The script preserves test ID order and writes only `ID` and `price`, matching the supplied sample CSV.

The fitted model and the holdout report are saved in `artifacts/`. The answer key is not read by the training script.
