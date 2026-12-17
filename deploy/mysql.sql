USE pulse_bp;
CREATE TABLE IF NOT EXISTS institution_scene (
  hospital VARCHAR(150) NOT NULL,
  scene VARCHAR(60) NOT NULL,
  n BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (hospital, scene)
) CHARACTER SET utf8mb4;
CREATE TABLE IF NOT EXISTS model_evaluation (
  architecture VARCHAR(70) NOT NULL,
  strategy VARCHAR(70) NOT NULL,
  val_mae DOUBLE NOT NULL,
  sbp_mae DOUBLE NOT NULL,
  dbp_mae DOUBLE NOT NULL,
  metrics JSON NOT NULL,
  PRIMARY KEY (architecture, strategy),
  INDEX idx_validation_mae (val_mae)
) CHARACTER SET utf8mb4;
