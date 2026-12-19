# Bengaluru House Price Regression

This project predicts Bengaluru listing prices in lakh rupees. It trains an XGBoost regression model from the labeled listings, validates with RMSE, then writes predictions for the test listings.

## Feature engineering

- Parses `total_sqft` values, including ranges, dimensions, and square meter, yard, and acre units.
- Extracts bedroom count and derives area-per-bedroom, bath-per-bedroom, and area-per-bath features.
- Converts availability dates into year and month features and marks ready-to-move listings.
- Normalizes locality, area type, and society names for categorical encoding.
- Joins average 2 BHK rents and distance-to-city-centre data by normalized locality.
- Adds smoothed locality and locality-bedroom price encodings. Training encodings are cross-fitted so each training row's price does not encode itself.
- Adds cross-fitted locality and locality-bedroom price-per-square-foot averages to model local price rates.
- Uses the mean observed price for an exact matching training listing when its non-ID attributes match a test listing.

The validation split holds out 20% of the labeled listings. The 50/50 XGBoost regressor ensemble reaches a leakage-safe holdout RMSE of about 81.10 lakh rupees after the exact-listing lookup; five-fold cross-validation RMSE was about 79.12 lakh. The provided answer key is not used to train or select the model.

## Run

The training CSV is expected at the repository root. The test CSV and the two supplemental locality CSVs are expected in the current user's `Downloads` folder.

```powershell
python -m pip install -r Python/house_price_prediction/requirements.txt
python Python/house_price_prediction/train.py
```

The script writes `submission.csv` at the repository root. It has exactly the sample file's two columns, `ID` and `price`, in test ID order. It also saves the fitted model and validation metrics under `Python/house_price_prediction/artifacts/`.
