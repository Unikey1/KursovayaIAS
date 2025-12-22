CREATE DATABASE fitness_admin;

\c fitness_admin


CREATE SCHEMA IF NOT EXISTS access;
CREATE SCHEMA IF NOT EXISTS clients;
CREATE SCHEMA IF NOT EXISTS employees;
CREATE SCHEMA IF NOT EXISTS schedule;
CREATE SCHEMA IF NOT EXISTS services;
CREATE SCHEMA IF NOT EXISTS subscriptions;
CREATE SCHEMA IF NOT EXISTS payments;

CREATE TABLE IF NOT EXISTS access.entry_logs
(
    id serial NOT NULL,
    client_id integer,
    zone_type integer,
    "time" timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    is_entry boolean NOT NULL,
    subscription_id integer,
    CONSTRAINT entry_logs_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS clients.clients
(
    id serial NOT NULL,
    full_name character varying(255) COLLATE pg_catalog."default" NOT NULL,
    phone character varying(20) COLLATE pg_catalog."default" NOT NULL,
    email character varying(255) COLLATE pg_catalog."default" NOT NULL,
    password_hash character varying(255) COLLATE pg_catalog."default" NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    is_active boolean DEFAULT true,
    CONSTRAINT clients_pkey PRIMARY KEY (id),
    CONSTRAINT clients_email_key UNIQUE (email),
    CONSTRAINT clients_phone_key UNIQUE (phone)
);

CREATE TABLE IF NOT EXISTS employees.employees
(
    id serial NOT NULL,
    full_name character varying(255) COLLATE pg_catalog."default" NOT NULL,
    phone character varying(20) COLLATE pg_catalog."default" NOT NULL,
    salary numeric(10, 2) NOT NULL,
    "position" character varying(100) COLLATE pg_catalog."default" NOT NULL,
    work_days jsonb,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT employees_pkey PRIMARY KEY (id),
    CONSTRAINT employees_phone_key UNIQUE (phone)
);

CREATE TABLE IF NOT EXISTS schedule.workouts
(
    id serial NOT NULL,
    workout_type character varying(100) COLLATE pg_catalog."default" NOT NULL,
    employee_id integer,
    start_time timestamp without time zone NOT NULL,
    end_time timestamp without time zone NOT NULL,
    status character varying(20) COLLATE pg_catalog."default" DEFAULT 'scheduled'::character varying,
    notes text COLLATE pg_catalog."default",
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    service_id integer,
    CONSTRAINT workouts_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS services.provided_services
(
    id serial NOT NULL,
    price numeric(10, 2) NOT NULL,
    service_date timestamp without time zone NOT NULL,
    notes text COLLATE pg_catalog."default",
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    subscription_id integer,
    CONSTRAINT provided_services_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS services.services
(
    id serial NOT NULL,
    name character varying(100) COLLATE pg_catalog."default" NOT NULL,
    type character varying(50) COLLATE pg_catalog."default" NOT NULL,
    description text COLLATE pg_catalog."default",
    price numeric(10, 2) NOT NULL,
    duration_minutes integer,
    is_active boolean DEFAULT true,
    subscription_id integer,
    CONSTRAINT services_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS subscriptions.subscription_types
(
    id serial NOT NULL,
    name character varying(100) COLLATE pg_catalog."default" NOT NULL,
    description text COLLATE pg_catalog."default",
    duration_days integer NOT NULL,
    price numeric(10, 2) NOT NULL,
    max_entries integer,
    zone_access text COLLATE pg_catalog."default",
    is_active boolean DEFAULT true,
    CONSTRAINT subscription_types_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS subscriptions.subscriptions
(
    id serial NOT NULL,
    client_id integer,
    subscription_type_id integer,
    start_date date NOT NULL,
    end_date date NOT NULL,
    entries_count integer DEFAULT 0,
    entries_limit integer,
    status character varying(20) COLLATE pg_catalog."default" DEFAULT 'active'::character varying,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT subscriptions_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS payments.payments
(
    id serial,
    client_id integer,
    subscription_id integer,
    service_id integer,
    amount numeric(10, 2) NOT NULL,
    payment_type character varying(50) COLLATE pg_catalog."default" NOT NULL,
    comment text COLLATE pg_catalog."default",
    payment_date timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    status character varying(20) COLLATE pg_catalog."default" DEFAULT 'completed'::character varying,
    provided_serivce_id integer,
    CONSTRAINT payments_pkey PRIMARY KEY (id),
    UNIQUE (provided_serivce_id)
);

CREATE TABLE IF NOT EXISTS access.zones
(
    id serial,
    zone_type character varying(50),
    description character varying(50),
    PRIMARY KEY (id)
);

ALTER TABLE IF EXISTS access.entry_logs
    ADD CONSTRAINT entry_logs_client_id_fkey FOREIGN KEY (client_id)
    REFERENCES clients.clients (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION;
CREATE INDEX IF NOT EXISTS idx_entry_logs_client
    ON access.entry_logs(client_id);


ALTER TABLE IF EXISTS access.entry_logs
    ADD FOREIGN KEY (zone_type)
    REFERENCES access.zones (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION
    NOT VALID;


ALTER TABLE IF EXISTS schedule.workouts
    ADD CONSTRAINT workouts_employee_id_fkey FOREIGN KEY (employee_id)
    REFERENCES employees.employees (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION;
CREATE INDEX IF NOT EXISTS idx_workouts_employee
    ON schedule.workouts(employee_id);


ALTER TABLE IF EXISTS schedule.workouts
    ADD FOREIGN KEY (service_id)
    REFERENCES services.services (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION
    NOT VALID;


ALTER TABLE IF EXISTS services.provided_services
    ADD FOREIGN KEY (subscription_id)
    REFERENCES subscriptions.subscriptions (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION
    NOT VALID;


ALTER TABLE IF EXISTS services.services
    ADD FOREIGN KEY (subscription_id)
    REFERENCES subscriptions.subscriptions (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION
    NOT VALID;


ALTER TABLE IF EXISTS subscriptions.subscriptions
    ADD CONSTRAINT subscriptions_client_id_fkey FOREIGN KEY (client_id)
    REFERENCES clients.clients (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION;
CREATE INDEX IF NOT EXISTS idx_subscriptions_client
    ON subscriptions.subscriptions(client_id);


ALTER TABLE IF EXISTS subscriptions.subscriptions
    ADD CONSTRAINT subscriptions_subscription_type_id_fkey FOREIGN KEY (subscription_type_id)
    REFERENCES subscriptions.subscription_types (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION;


ALTER TABLE IF EXISTS payments.payments
    ADD FOREIGN KEY (provided_serivce_id)
    REFERENCES services.provided_services (id) MATCH SIMPLE
    ON UPDATE NO ACTION
    ON DELETE NO ACTION
    NOT VALID;
    
-- 1. Зоны доступа
INSERT INTO access.zones (zone_type, description) VALUES
('gym', 'Тренажерный зал'),
('pool', 'Бассейн'),
('yoga', 'Йога-зал'),
('boxing', 'Боксерский ринг');

-- 2. Клиенты
INSERT INTO clients.clients (full_name, phone, email, password_hash) VALUES
('Иванов Иван', '+79161234567', 'ivanov@mail.ru', 'hash1'),
('Петрова Анна', '+79169876543', 'petrova@mail.ru', 'hash2'),
('Сидоров Алексей', '+79161112233', 'sidorov@mail.ru', 'hash3');

-- 3. Сотрудники
INSERT INTO employees.employees (full_name, phone, salary, position) VALUES
('Тренер Сергей', '+79165554433', 50000.00, 'старший тренер'),
('Администратор Мария', '+79167778899', 40000.00, 'администратор'),
('Инструктор Ольга', '+79163332211', 45000.00, 'инструктор йоги');

-- 4. Типы подписок
INSERT INTO subscriptions.subscription_types (name, description, duration_days, price, max_entries, zone_access) VALUES
('Базовый', 'Доступ в тренажерный зал', 30, 2000.00, 12, 'gym'),
('Премиум', 'Полный доступ ко всем зонам', 30, 5000.00, 9999, 'gym,pool,yoga'),
('Разовый', 'Разовое посещение', 1, 300.00, 1, 'gym');

-- 5. Подписки клиентов
INSERT INTO subscriptions.subscriptions (client_id, subscription_type_id, start_date, end_date) VALUES
(1, 1, '2024-01-01', '2024-01-31'),
(2, 2, '2024-01-01', '2024-01-31'),
(3, 3, '2024-01-15', '2024-01-15');

-- 6. Услуги
INSERT INTO services.services (name, type, description, price, duration_minutes) VALUES
('Персональная тренировка', 'training', 'Индивидуальная тренировка с тренером', 1500.00, 60),
('Массаж', 'wellness', 'Спортивный массаж', 2000.00, 60),
('Йога для начинающих', 'group', 'Групповое занятие по йоге', 800.00, 90);

-- 7. Оказанные услуги
INSERT INTO services.provided_services ( price, service_date, subscription_id) VALUES
(1500.00, '2024-01-10 10:00:00', 1),
(800.00, '2024-01-11 18:00:00', 2);

-- 8. Расписание тренировок
INSERT INTO schedule.workouts (workout_type, employee_id, start_time, end_time) VALUES
('Силовая тренировка', 1, '2024-01-12 10:00:00', '2024-01-12 11:00:00'),
('Йога', 3, '2024-01-12 18:00:00', '2024-01-12 19:30:00');

-- 9. Логи входов/выходов
INSERT INTO access.entry_logs (client_id, zone_type, time, is_entry, subscription_id) VALUES
(1, 1, '2024-01-10 09:30:00', true, 1),
(1, 1, '2024-01-10 10:30:00', false, 1);

-- 10. Платежи
INSERT INTO payments.payments (client_id, subscription_id, amount, payment_type) VALUES
(1, 1, 2000.00, 'card'),
(2, 2, 5000.00, 'cash'),
(1, NULL, 1500.00, 'card');