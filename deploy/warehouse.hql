CREATE DATABASE IF NOT EXISTS pulse_bp;
USE pulse_bp;
CREATE EXTERNAL TABLE IF NOT EXISTS measurements (
  id BIGINT, subject STRING, measured_at STRING, hospital STRING, source STRING,
  historical_model STRING, historical_strategy STRING, bhs_source_flag STRING, aami_source_flag STRING,
  gender STRING, bp_history STRING, posture STRING, period STRING,
  age DOUBLE, height_cm DOUBLE, weight_kg DOUBLE, bmi DOUBLE,
  pwv DOUBLE, ptt_ms DOUBLE, heart_rate DOUBLE, hrv_rmssd DOUBLE, augmentation_index DOUBLE,
  snr_db DOUBLE, t1_ms DOUBLE, t2_ms DOUBLE, p1_amp DOUBLE, dicrotic DOUBLE,
  cuff_sbp DOUBLE, cuff_dbp DOUBLE, cuff_map DOUBLE, est_sbp DOUBLE, est_dbp DOUBLE,
  sample_rate DOUBLE, seq_len DOUBLE, window_sec DOUBLE, sbp_error DOUBLE, dbp_error DOUBLE,
  mae_sbp DOUBLE, rmse_sbp DOUBLE, sd_error DOUBLE, bhs_grade_a_pct DOUBLE,
  historical_sbp_error DOUBLE, historical_dbp_error DOUBLE, wave ARRAY<DOUBLE>
)
PARTITIONED BY (month STRING, scene STRING)
STORED AS PARQUET LOCATION '${hivevar:base}/measurements';
CREATE EXTERNAL TABLE IF NOT EXISTS features (
  id BIGINT, wave ARRAY<DOUBLE>, physio ARRAY<DOUBLE>,
  gender_ohe ARRAY<DOUBLE>, bp_history_ohe ARRAY<DOUBLE>, scene_ohe ARRAY<DOUBLE>,
  posture_ohe ARRAY<DOUBLE>, period_ohe ARRAY<DOUBLE>
)
PARTITIONED BY (month STRING, scene STRING)
STORED AS PARQUET LOCATION '${hivevar:base}/features';
SET hive.msck.path.validation=ignore;
MSCK REPAIR TABLE measurements;
MSCK REPAIR TABLE features;
SELECT COUNT(*) FROM measurements;
SELECT COUNT(*) FROM features;
SELECT id, size(wave), cuff_sbp, cuff_dbp FROM measurements WHERE month='2026-06' LIMIT 3;
