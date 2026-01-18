FROM python:3.11-slim

WORKDIR /app

# Устанавливаем системные зависимости
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt  
RUN pip install prometheus-client

COPY src/ .

# Специальная команда для переустановки bcrypt
RUN pip uninstall -y bcrypt passlib && \
    pip install bcrypt==4.0.1 passlib==1.7.4

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
