"""
run_pipeline.py - Runs the full pipeline: clean -> transform -> KPIs.

Usage (from project root):
    python src/run_pipeline.py --config config/pipeline.yaml
"""

import argparse
import logging

import clean
import kpis
import transform

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Run clean + transform + KPIs.")
    parser.add_argument("--config", default="config/pipeline.yaml", help="Path to pipeline config")
    config = parser.parse_args().config

    logging.info("Step 1/3: clean")
    clean.run(config)
    logging.info("Step 2/3: transform")
    transform.run(config)
    logging.info("Step 3/3: KPIs and health status")
    kpis.run(config)
    logging.info("Pipeline finished successfully")
