from fastapi import FastAPI, HTTPException, Query, Depends, status, Request
from pydantic import BaseModel, Field
from datetime import datetime, date, timedelta
from typing import List, Optional, Dict, Any
import asyncpg
import os
import redis
from enum import Enum
from sqlalchemy import create_engine, Column, Integer
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import sessionmaker
import json
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter, Histogram
import time

app = FastAPI(
    title="Subscription Service - Fitness Club",
    description="Микросервис для управления абонементами и тарифами",
    version="1.0.0"
)

# Создаем метрики
REQUEST_COUNT = Counter(
    'fastapi_requests_total',
    'Total HTTP Requests',
    ['method', 'endpoint', 'status_code']
)

REQUEST_LATENCY = Histogram(
    'fastapi_request_duration_seconds',
    'HTTP request duration in seconds',
    ['method', 'endpoint']
)

# Настройка CORS с более широкими настройками
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Для разработки разрешаем все origins
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=3600,
)

# Middleware для метрик
@app.middleware("http")
async def add_prometheus_middleware(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    
    REQUEST_COUNT.labels(
        method=request.method,
        endpoint=request.url.path,
        status_code=response.status_code
    ).inc()
    
    REQUEST_LATENCY.labels(
        method=request.method,
        endpoint=request.url.path
    ).observe(process_time)
    
    return response

# Эндпоинт для метрик
@app.get("/metrics")
async def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )


# Добавьте обработчик OPTIONS для всех путей
@app.options("/{path:path}")
async def options_handler(path: str):
    return JSONResponse(
        status_code=200,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*",
        }
    )


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_admin")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/1")
redis_client = redis.from_url(REDIS_URL)

class SubscriptionTypeResponse(BaseModel):
    id: int
    name: str
    description: str
    duration_days: int
    price: float
    max_entries: int
    zone_access: str
    is_active: bool

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

@app.get("/")
def root():
    return {"service": "Subscription Service", "status": "running", "endpoints": ["/", "/health", "/types", "/test"]}

@app.get("/types", response_model=List[SubscriptionTypeResponse])
async def get_subscription_types():
    """Получить типы абонементов"""
    try:
        async with app.state.pool.acquire() as conn:
            types = await conn.fetch(
                "SELECT * FROM subscriptions.subscription_types WHERE is_active = TRUE ORDER BY price"
            )

            return [
                SubscriptionTypeResponse(
                    id=t['id'],
                    name=t['name'],
                    description=t['description'],
                    duration_days=t['duration_days'],
                    price=float(t['price']),
                    max_entries=t['max_entries'],
                    zone_access=t['zone_access'],
                    is_active=t['is_active']
                ) for t in types
            ]
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class SubscriptionResponse(BaseModel):
    id: int
    client_id: int
    client_name: Optional[str]
    subscription_type: SubscriptionTypeResponse
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    entries_count: int
    entries_limit: Optional[int]
    status: str
    days_remaining: int
    created_at: datetime

class PurchaseSubscriptionRequest(BaseModel):
    subscription_type_id: int
    client_id: int
    auto_renewal: bool = False

class RenewSubscriptionRequest(BaseModel):
    subscription_id: int 
    client_id: int
    extend_days: int 

class DeactivateSubscriptionRequest(BaseModel):
    subscription_id: int    

@app.get("/client/{client_id}",
         response_model=List[SubscriptionResponse],
         summary="Получить абонементы клиента",
         description="Возвращает список всех абонементов указанного клиента")
async def get_client_subscriptions(client_id: int):
    cache_key = f"subscriptions:client:{client_id}"
    cached = redis_client.get(cache_key)
    
    if cached:
        try:
            # Пробуем распарсить как JSON
            cached_data = json.loads(cached)
        except json.JSONDecodeError:
            # Если это не JSON, пробуем eval (для обратной совместимости)
            try:
                cached_data = eval(cached)
            except:
                # Если оба способа не работают, очищаем кэш
                redis_client.delete(cache_key)
                cached_data = None
        
        if cached_data:
            # Преобразуем данные в объекты
            result_list = []
            for item in cached_data:
                # Преобразуем строки дат обратно в datetime
                if isinstance(item, dict):
                    for date_field in ['start_date', 'end_date', 'created_at']:
                        if date_field in item and isinstance(item[date_field], str):
                            try:
                                item[date_field] = datetime.fromisoformat(item[date_field].replace('Z', '+00:00'))
                            except:
                                pass
                    
                    # Преобразуем subscription_type если нужно
                    if 'subscription_type' in item and isinstance(item['subscription_type'], dict):
                        item['subscription_type'] = SubscriptionTypeResponse(**item['subscription_type'])
                    
                    result_list.append(SubscriptionResponse(**item))
            
            return result_list
    
    async with app.state.pool.acquire() as conn:
        subscriptions = await conn.fetch("""
            SELECT s.*, s.zones, st.name, st.description, st.duration_days, 
                   st.price, st.max_entries, st.is_active,
                   c.full_name as client_name
            FROM subscriptions.subscriptions s
            JOIN subscriptions.subscription_types st ON s.subscription_type_id = st.id
            LEFT JOIN clients.clients c ON s.client_id = c.id
            WHERE s.client_id = $1
            ORDER BY s.created_at DESC
        """, client_id)
        
        result = []
        today = date.today()
        
        for sub in subscriptions:
            end_date = sub['end_date']
            days_remaining = (end_date - today).days if end_date > today else 0
            
            subscription_response = SubscriptionResponse(
                id=sub['id'],
                client_id=sub['client_id'],
                client_name=sub['client_name'],
                subscription_type=SubscriptionTypeResponse(
                    id=sub['subscription_type_id'],
                    name=sub['name'],
                    description=sub['description'],
                    duration_days=sub['duration_days'],
                    price=float(sub['price']),
                    max_entries=sub['max_entries'],
                    zone_access=sub['zones'],
                    is_active=sub['is_active']
                ),
                start_date=sub['start_date'],
                end_date=end_date,
                entries_count=sub['entries_count'],
                entries_limit=sub['entries_limit'],
                status=sub['status'],
                days_remaining=days_remaining,
                created_at=sub['created_at']
            )
            result.append(subscription_response)
        
        # Сериализуем через JSON с преобразованием datetime в строки
        try:
            serialized_data = json.dumps(
                [item.dict() for item in result],
                default=str  # Преобразует datetime в строки
            )
            redis_client.setex(cache_key, 60, serialized_data)
        except Exception as e:
            print(f"Ошибка при сохранении в кэш: {e}")
            # В случае ошибки просто не сохраняем в кэш
        
        return result     

@app.post("/purchase",
          status_code=201,
          summary="Купить абонемент",
          description="Покупка нового абонемента для клиента")
async def purchase_subscription(request: PurchaseSubscriptionRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем тип абонемента
            sub_type = await conn.fetchrow(
                """SELECT * FROM subscriptions.subscription_types 
                   WHERE id = $1 AND is_active = TRUE""",
                request.subscription_type_id
            )
            
            if not sub_type:
                raise HTTPException(status_code=404, detail="Тип абонемента не найден или неактивен")
            
            # Проверяем клиента
            client = await conn.fetchrow(
                "SELECT id FROM clients.clients WHERE id = $1 AND is_active = TRUE",
                request.client_id
            )
            
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            
            # Проверяем активные абонементы
            active_subs = await conn.fetchrow("""
                SELECT COUNT(*) as count FROM subscriptions.subscriptions 
                WHERE client_id = $1 AND status = 'active' AND end_date >= CURRENT_DATE
            """, request.client_id)
            
            if active_subs['count'] > 0:
                raise HTTPException(
                    status_code=400, 
                    detail="У клиента уже есть активный абонемент"
                )
            
            # Получаем доступные зоны из типа абонемента
            zone_access = sub_type.get('zone_access')
            
            # Преобразуем zone_access в формат для хранения в столбце zones
            if zone_access:
                # Если zone_access это массив, преобразуем в строку
                if isinstance(zone_access, list):
                    zones_str = ','.join(zone_access)
                # Если это строка с разделителями
                elif isinstance(zone_access, str) and ',' in zone_access:
                    zones_str = zone_access
                # Если это просто строка с одной зоной
                elif isinstance(zone_access, str):
                    zones_str = zone_access
                else:
                    zones_str = ''
            else:
                zones_str = ''
            
            # Создаем абонемент с информацией о зонах
            start_date = date.today()
            end_date = start_date + timedelta(days=sub_type['duration_days'])
            
            new_sub = await conn.fetchrow("""
                INSERT INTO subscriptions.subscriptions 
                (client_id, subscription_type_id, start_date, end_date, 
                 entries_limit, status, zones, created_at)
                VALUES ($1, $2, $3, $4, $5, 'active', $6, CURRENT_TIMESTAMP)
                RETURNING id, zones
            """, 
                request.client_id, 
                request.subscription_type_id, 
                start_date, 
                end_date, 
                sub_type['max_entries'],
                zones_str  # Добавляем зоны
            )
            
            # Создаем запись об оплате
            await conn.execute("""
                INSERT INTO payments.payments 
                (client_id, subscription_id, amount, payment_type, status, payment_date)
                VALUES ($1, $2, $3, 'card', 'completed', CURRENT_TIMESTAMP)
            """, request.client_id, new_sub['id'], sub_type['price'])
            
            # Очищаем кеш
            redis_client.delete(f"subscriptions:client:{request.client_id}")
            
            return {
                "message": "Абонемент успешно приобретен",
                "subscription_id": new_sub['id'],
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "price": float(sub_type['price']),
                "entries_limit": sub_type['max_entries'],
                "zones": zones_str.split(',') if zones_str else []  # Возвращаем список зон
            }

@app.post("/subscription/renew",
          summary="Продлить абонемент",
          description="Продление существующего абонемента на срок его типа")
async def renew_subscription(request: RenewSubscriptionRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Получаем текущий абонемент и информацию о типе
            subscription = await conn.fetchrow("""
                SELECT s.*, st.duration_days, st.price, st.max_entries, st.zone_access
                FROM subscriptions.subscriptions s
                JOIN subscriptions.subscription_types st ON s.subscription_type_id = st.id
                WHERE s.id = $1 AND s.client_id = $2
            """, request.subscription_id, request.client_id)
            
            if not subscription:
                raise HTTPException(status_code=404, detail="Абонемент не найден")
            
            # Получаем информацию о типе абонемента для зон
            sub_type = await conn.fetchrow("""
                SELECT duration_days, zone_access, max_entries 
                FROM subscriptions.subscription_types 
                WHERE id = $1
            """, subscription['subscription_type_id'])
            
            if not sub_type:
                raise HTTPException(status_code=404, detail="Тип абонемента не найден")
            
            # Определяем новые даты и параметры
            start_date = date.today()
            end_date = start_date + timedelta(days=request.extend_days)
            
            # Определяем статус и количество посещений
            new_status = 'active'
            entries_count = 0  # Сбрасываем счетчик посещений при продлении
            
            # Обновляем абонемент с учетом всех новых полей
            await conn.execute("""
                UPDATE subscriptions.subscriptions 
                SET 
                    start_date = $1,
                    end_date = $2,
                    status = $3,
                    entries_count = $4,
                    zones = $5,
                    created_at = CURRENT_TIMESTAMP
                WHERE id = $6 AND client_id = $7
            """, 
            start_date,
            end_date,
            new_status,
            entries_count,
            sub_type['zone_access'],  # zones из subscription_types.zone_access
            request.subscription_id,
            request.client_id)
            
            # Создаем запись об оплате
            await conn.execute("""
                INSERT INTO payments.payments 
                (client_id, subscription_id, amount, payment_type, status, payment_date)
                VALUES ($1, $2, $3, 'card', 'completed', CURRENT_TIMESTAMP)
            """, request.client_id, request.subscription_id, subscription['price'])
            
            # Очищаем кеш
            redis_client.delete(f"subscriptions:client:{request.client_id}")
            
            return {
                "message": "Абонемент успешно продлен",
                "subscription_id": request.subscription_id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "status": new_status,
                "entries_count": entries_count,
                "zones": sub_type['zone_access'],
                "price": float(subscription['price'])
            }

@app.post("/doInactive",
          summary="Деактивировать абонемент",
          description="Перевод абонемента в неактивный статус")
async def deactivate_subscription(request: DeactivateSubscriptionRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем существование абонемента
            subscription = await conn.fetchrow("""
                SELECT * FROM subscriptions.subscriptions 
                WHERE id = $1
            """, request.subscription_id)
            
            if not subscription:
                raise HTTPException(status_code=404, detail="Абонемент не найден")
            
            # Обновляем статус на inactive
            await conn.execute("""
                UPDATE subscriptions.subscriptions 
                SET status = 'inactive'
                WHERE id = $1 
            """, request.subscription_id)
            
            
            return {
                "message": "Абонемент успешно деактивирован",
                "subscription_id": request.subscription_id,
                "status": "inactive",
                "updated_at": date.today().isoformat()
            }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
