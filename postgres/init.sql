CREATE DATABASE fitness_admin;

\c fitness_admin

-- Клиенты (users)
CREATE SCHEMA IF NOT EXISTS clients;

CREATE TABLE clients.clients (
    id SERIAL PRIMARY KEY,
    full_name VARCHAR(255) NOT NULL,
    phone VARCHAR(20) UNIQUE NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE
);

-- Сотрудники
CREATE SCHEMA IF NOT EXISTS employees;

CREATE TABLE employees.employees (
    id SERIAL PRIMARY KEY,
    full_name VARCHAR(255) NOT NULL,
    phone VARCHAR(20) UNIQUE NOT NULL,
    salary DECIMAL(10,2) NOT NULL,
    position VARCHAR(100) NOT NULL,
    work_days JSONB, -- Храним дни работы в формате ["mon", "tue", "wed"...]
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Абонементы
CREATE SCHEMA IF NOT EXISTS subscriptions;

CREATE TABLE subscriptions.subscription_types (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    duration_days INTEGER NOT NULL,
    price DECIMAL(10,2) NOT NULL,
    max_entries INTEGER, -- Счетчик входов (NULL = безлимит)
    zone_access JSONB, -- Доступные зоны ["gym", "pool", "group"]
    is_active BOOLEAN DEFAULT TRUE
);

CREATE TABLE subscriptions.subscriptions (
    id SERIAL PRIMARY KEY,
    client_id INTEGER REFERENCES clients.clients(id),
    subscription_type_id INTEGER REFERENCES subscriptions.subscription_types(id),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    entries_count INTEGER DEFAULT 0,
    entries_limit INTEGER, -- Максимальное количество посещений
    status VARCHAR(20) DEFAULT 'active' 
        CHECK (status IN ('active', 'expired', 'frozen', 'cancelled')),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Услуги
CREATE SCHEMA IF NOT EXISTS services;

CREATE TABLE services.services (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    type VARCHAR(50) NOT NULL,
    description TEXT,
    price DECIMAL(10,2) NOT NULL,
    duration_minutes INTEGER,
    is_active BOOLEAN DEFAULT TRUE
);

-- Предоставленные услуги
CREATE TABLE services.provided_services (
    id SERIAL PRIMARY KEY,
    client_id INTEGER REFERENCES clients.clients(id),
    service_id INTEGER REFERENCES services.services(id),
    employee_id INTEGER REFERENCES employees.employees(id),
    price DECIMAL(10,2) NOT NULL,
    service_date TIMESTAMP NOT NULL,
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Оплаты
CREATE SCHEMA IF NOT EXISTS payments;

CREATE TABLE payments.payments (
    id SERIAL PRIMARY KEY,
    client_id INTEGER REFERENCES clients.clients(id),
    subscription_id INTEGER REFERENCES subscriptions.subscriptions(id),
    service_id INTEGER REFERENCES services.services(id),
    amount DECIMAL(10,2) NOT NULL,
    payment_type VARCHAR(50) NOT NULL,
    comment TEXT,
    payment_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(20) DEFAULT 'completed' 
        CHECK (status IN ('pending', 'completed', 'failed', 'refunded'))
);

-- Расписание
CREATE SCHEMA IF NOT EXISTS schedule;

CREATE TABLE schedule.workouts (
    id SERIAL PRIMARY KEY,
    workout_type VARCHAR(100) NOT NULL,
    employee_id INTEGER REFERENCES employees.employees(id),
    client_id INTEGER REFERENCES clients.clients(id),
    start_time TIMESTAMP NOT NULL,
    end_time TIMESTAMP NOT NULL,
    status VARCHAR(20) DEFAULT 'scheduled' 
        CHECK (status IN ('scheduled', 'completed', 'cancelled', 'no_show')),
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Счетчик входов
CREATE SCHEMA IF NOT EXISTS access;

CREATE TABLE access.entry_logs (
    id SERIAL PRIMARY KEY,
    client_id INTEGER REFERENCES clients.clients(id),
    zone_type VARCHAR(50) NOT NULL,
    entry_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    exit_time TIMESTAMP,
    is_entry BOOLEAN NOT NULL, -- true = вход, false = выход
    subscription_id INTEGER REFERENCES subscriptions.subscriptions(id)
);

-- Индексы для оптимизации
CREATE INDEX idx_clients_email ON clients.clients(email);
CREATE INDEX idx_clients_phone ON clients.clients(phone);
CREATE INDEX idx_subscriptions_client ON subscriptions.subscriptions(client_id);
CREATE INDEX idx_subscriptions_end_date ON subscriptions.subscriptions(end_date);
CREATE INDEX idx_workouts_client ON schedule.workouts(client_id);
CREATE INDEX idx_workouts_employee ON schedule.workouts(employee_id);
CREATE INDEX idx_workouts_time ON schedule.workouts(start_time);
CREATE INDEX idx_entry_logs_client ON access.entry_logs(client_id);
CREATE INDEX idx_entry_logs_time ON access.entry_logs(entry_time);

-- Тестовые данные
INSERT INTO subscriptions.subscription_types 
(name, description, duration_days, price, max_entries, zone_access) VALUES
('Разовый', 'Разовое посещение', 1, 500, 1, '["gym"]'),
('Месячный безлимит', 'Безлимитные посещения на месяц', 30, 3000, NULL, '["gym", "group"]'),
('3 месяца + бассейн', 'Посещение зала, групповых и бассейна', 90, 8000, NULL, '["gym", "group", "pool"]'),
('10 посещений', 'Пакет из 10 посещений', 365, 4500, 10, '["gym"]');

INSERT INTO services.services 
(name, type, description, price, duration_minutes) VALUES
('Персональная тренировка', 'Тренировка', 'Индивидуальное занятие с тренером', 1500, 60),
('Массаж', 'Процедура', 'Спортивный массаж', 2000, 60),
('Йога', 'Групповое', 'Занятие йогой в группе', 500, 60),
('Функциональный тренинг', 'Групповое', 'Интенсивная групповая тренировка', 600, 45);

INSERT INTO employees.employees 
(full_name, phone, salary, position, work_days) VALUES
('Иванов Иван Иванович', '+79161234567', 50000, 'Тренер', '["mon", "tue", "wed", "thu", "fri"]'),
('Петрова Анна Сергеевна', '+79167654321', 45000, 'Инструктор по йоге', '["tue", "thu", "sat"]'),
('Сидоров Алексей Петрович', '+79169998877', 40000, 'Массажист', '["mon", "wed", "fri"]');
