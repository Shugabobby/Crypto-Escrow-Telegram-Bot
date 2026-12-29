-- PostgreSQL schema for Crypto Escrow Telegram Bot.
-- The application also creates these tables automatically at startup.

CREATE TABLE IF NOT EXISTS intervals_timeouts (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);

CREATE TABLE IF NOT EXISTS trade (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);

CREATE TABLE IF NOT EXISTS txns (
    id VARCHAR(255) PRIMARY KEY,
    data TEXT NOT NULL,
    item_id VARCHAR(255),
    buyer VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS user_trade (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);

CREATE TABLE IF NOT EXISTS lockmanager (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);

CREATE TABLE IF NOT EXISTS items (
    id VARCHAR(255) PRIMARY KEY,
    data TEXT NOT NULL,
    seller VARCHAR(255),
    tags TEXT
);

CREATE TABLE IF NOT EXISTS wallets (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);

CREATE TABLE IF NOT EXISTS wallet_checker_queue (
    "key" VARCHAR(255) PRIMARY KEY,
    "value" TEXT
);
