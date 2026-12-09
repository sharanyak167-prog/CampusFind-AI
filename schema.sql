-- CampusFind AI - MySQL 8.0 Database Schema
CREATE DATABASE IF NOT EXISTS campusfind_ai CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE campusfind_ai;

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    usn_or_id VARCHAR(40) NOT NULL UNIQUE,
    email VARCHAR(160) NOT NULL UNIQUE,
    role ENUM('student', 'faculty', 'admin') NOT NULL DEFAULT 'student',
    department VARCHAR(80) DEFAULT NULL,
    phone VARCHAR(20) DEFAULT NULL,
    password_hash VARCHAR(255) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS item_reports (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    report_type ENUM('lost', 'found') NOT NULL,
    title VARCHAR(160) NOT NULL,
    category VARCHAR(60) NOT NULL,
    description TEXT NOT NULL,
    location VARCHAR(120) NOT NULL,
    incident_date DATETIME NOT NULL,
    image_path VARCHAR(255) DEFAULT NULL,
    verification_hint VARCHAR(255) DEFAULT NULL,
    status ENUM('open', 'matched', 'claim_pending', 'resolved') NOT NULL DEFAULT 'open',
    text_embedding JSON DEFAULT NULL,
    image_embedding JSON DEFAULT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_item_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_report_type_status (report_type, status),
    INDEX idx_category (category),
    INDEX idx_location (location)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS match_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    lost_item_id INT NOT NULL,
    found_item_id INT NOT NULL,
    text_score FLOAT NOT NULL DEFAULT 0.0,
    image_score FLOAT NOT NULL DEFAULT 0.0,
    location_score FLOAT NOT NULL DEFAULT 0.0,
    date_score FLOAT NOT NULL DEFAULT 0.0,
    overall_score FLOAT NOT NULL DEFAULT 0.0,
    status ENUM('suggested', 'dismissed', 'claimed', 'resolved') NOT NULL DEFAULT 'suggested',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_lost_found (lost_item_id, found_item_id),
    CONSTRAINT fk_match_lost FOREIGN KEY (lost_item_id) REFERENCES item_reports(id) ON DELETE CASCADE,
    CONSTRAINT fk_match_found FOREIGN KEY (found_item_id) REFERENCES item_reports(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS claim_verifications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    match_id INT DEFAULT NULL,
    lost_item_id INT DEFAULT NULL,
    found_item_id INT NOT NULL,
    claimant_id INT NOT NULL,
    proof_description TEXT NOT NULL,
    contact_info VARCHAR(120) DEFAULT NULL,
    status ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',
    reviewer_notes TEXT DEFAULT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at DATETIME DEFAULT NULL,
    CONSTRAINT fk_claim_match FOREIGN KEY (match_id) REFERENCES match_records(id) ON DELETE SET NULL,
    CONSTRAINT fk_claim_lost FOREIGN KEY (lost_item_id) REFERENCES item_reports(id) ON DELETE SET NULL,
    CONSTRAINT fk_claim_found FOREIGN KEY (found_item_id) REFERENCES item_reports(id) ON DELETE CASCADE,
    CONSTRAINT fk_claim_user FOREIGN KEY (claimant_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS notifications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    title VARCHAR(160) NOT NULL,
    message TEXT NOT NULL,
    related_item_id INT DEFAULT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
