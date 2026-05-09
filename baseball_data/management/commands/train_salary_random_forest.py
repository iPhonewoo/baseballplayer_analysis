"""
Django command: train_salary_random_forest

說明:
訓練「球員平均年薪」預測模型。程式會將 Player、BattingStat、PitchingStat、
FieldingStat 的所有可數值化資料彙整為自變數，並把 ContractSalary 的平均 salary
作為因變數，使用 scikit-learn RandomForestRegressor 建立模型。

執行方式:
python manage.py train_salary_random_forest
python manage.py train_salary_random_forest --output artifacts\\salary_random_forest.joblib
python manage.py train_salary_random_forest --test-size 0.25 --n-estimators 500
python manage.py train_salary_random_forest --max-depth 12 --min-samples-leaf 2
"""

import argparse

from django.core.management.base import BaseCommand, CommandError

from baseball_data.ml.salary_random_forest import train_salary_random_forest


class Command(BaseCommand):
    help = "Train a random forest model that predicts average player salary from player stats."

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py train_salary_random_forest\n"
            "  python manage.py train_salary_random_forest --output artifacts\\salary_random_forest.joblib\n"
            "  python manage.py train_salary_random_forest --test-size 0.25 --n-estimators 500\n"
            "  python manage.py train_salary_random_forest --max-depth 12 --min-samples-leaf 2"
        )
        parser.add_argument(
            "--output",
            default="artifacts\\salary_random_forest.joblib",
            help="Where to save the trained joblib model artifact.",
        )
        parser.add_argument(
            "--test-size",
            type=float,
            default=0.2,
            help="Fraction of rows used for test evaluation. Default: 0.2.",
        )
        parser.add_argument(
            "--random-state",
            type=int,
            default=42,
            help="Random seed for reproducible train/test split and model training.",
        )
        parser.add_argument(
            "--n-estimators",
            type=int,
            default=300,
            help="Number of trees in the random forest.",
        )
        parser.add_argument(
            "--max-depth",
            type=int,
            default=None,
            help="Maximum tree depth. Leave empty for unlimited depth.",
        )
        parser.add_argument(
            "--min-samples-leaf",
            type=int,
            default=1,
            help="Minimum samples required at each leaf node.",
        )

    def handle(self, *args, **options):
        try:
            result = train_salary_random_forest(
                output_path=options["output"],
                test_size=options["test_size"],
                random_state=options["random_state"],
                n_estimators=options["n_estimators"],
                max_depth=options["max_depth"],
                min_samples_leaf=options["min_samples_leaf"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        metrics = result.metrics
        r2 = "N/A" if metrics["r2"] is None else f"{metrics['r2']:.4f}"
        self.stdout.write(self.style.SUCCESS("Random forest salary model trained."))
        self.stdout.write(f"Rows: {metrics['rows']}")
        self.stdout.write(f"Features: {metrics['features']}")
        self.stdout.write(f"Train rows: {metrics['train_rows']}")
        self.stdout.write(f"Test rows: {metrics['test_rows']}")
        self.stdout.write(f"MAE: {metrics['mae']:.2f}")
        self.stdout.write(f"RMSE: {metrics['rmse']:.2f}")
        self.stdout.write(f"R2: {r2}")
        if result.output_path:
            self.stdout.write(f"Saved model: {result.output_path}")
