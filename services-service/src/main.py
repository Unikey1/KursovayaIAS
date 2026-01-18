from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel
from datetime import datetime, date, timedelta
from typing import List, Optional
import asyncpg
import os
import redis
import json
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter, Histogram
import time

app = FastAPI(
    title="Services & Payments Service - Fitness Club",
    description="Микросервис для управления услугами и платежами",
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


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_club")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/3")
redis_client = redis.from_url(REDIS_URL)

class PaymentResponse(BaseModel):
    id: int
    client_id: int
    client_name: Optional[str]
    subscription_id: Optional[int]
    service_id: Optional[int]
    service_name: Optional[str]
    amount: float
    payment_type: str
    comment: Optional[str]
    payment_date: Optional[datetime]
    status: str

class ZonePurchaseRequest(BaseModel):
    client_id: int
    zone_name: str
    price: float 
    subscription_id: Optional[int]


@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ==================== УСЛУГИ ====================

@app.get("/zones/available")
async def get_zone_services(client_id: Optional[int] = None):
    # Базовые настройки цен
    MONTH_DAYS = 30
    BASE_PRICES = {'gym': 1500.0, 'pool': 2000.0, 'yoga': 1200.0}
    
    zones = [
        {
            "id": 1,
            "name": "Gym Access",
            "description": "Полный доступ в тренажерный зал 24/7...",
            "base_price": BASE_PRICES['gym'],
            "zone_name": "gym",
            "icon": "🏋️",
            "features": ["Все тренажеры", "Персональный шкафчик", "Душ", "Полотенце"]
        },
        {
            "id": 2,
            "name": "Pool Access",
            "description": "Посещение бассейна и SPA-зоны...",
            "base_price": BASE_PRICES['pool'],
            "zone_name": "pool",
            "icon": "🏊",
            "features": ["25-метровый бассейн", "Детская зона", "Сауна", "Инструктор"]
        },
        {
            "id": 3,
            "name": "Yoga Access",
            "description": "Занятия йогой и медитацией...",
            "base_price": BASE_PRICES['yoga'],
            "zone_name": "yoga",
            "icon": "🧘",
            "features": ["Утренние занятия", "Йога-нидра", "Медитация", "Коврики предоставляются"]
        }
    ]
    
    if client_id:
        async with app.state.pool.acquire() as conn:
            # Получаем абонемент клиента
            subscription = await conn.fetchrow("""
                SELECT end_date, zones 
                FROM subscriptions.subscriptions 
                WHERE client_id = $1 AND status = 'active' AND end_date >= CURRENT_DATE
                LIMIT 1
            """, client_id)
            
            if subscription:
                end_date = subscription['end_date']
                today = date.today()
                remaining_days = (end_date - today).days
                
                # Получаем уже имеющиеся зоны
                existing_zones_str = subscription['zones'] or ""
                existing_zones = [z.strip().lower() for z in existing_zones_str.split(',') if z.strip()]
                
                for zone in zones:
                    zone_name = zone["zone_name"]
                    
                    if zone_name in existing_zones:
                        zone["price"] = 0.0
                        zone["price_description"] = "Уже есть в абонементе"
                    elif remaining_days > 0:
                        # Расчёт пропорциональной цены
                        daily_price = zone["base_price"] / MONTH_DAYS
                        proportional_price = round(daily_price * remaining_days)
                        # Округляем до 50 рублей
                        zone["price"] = proportional_price
                        zone["price_description"] = f"За {remaining_days} оставшихся дней"
                    else:
                        zone["price"] = zone["base_price"]
                        zone["price_description"] = "Полная месячная цена"
            else:
                for zone in zones:
                    zone["price"] = zone["base_price"]
                    zone["price_description"] = "Полная месячная цена"
    else:
        for zone in zones:
            zone["price"] = zone["base_price"]
            zone["price_description"] = "Полная месячная цена"
    
    return zones

@app.get("/zones/{client_id}",
         summary="Получить доступные зоны клиента",
         description="Возвращает список зон, доступных клиенту по абонементу")
async def get_client_zones(client_id: int):
    async with app.state.pool.acquire() as conn:
        # Получаем активный абонемент клиента
        subscription = await conn.fetchrow("""
            SELECT id, zones, status, start_date, end_date
            FROM subscriptions.subscriptions 
            WHERE client_id = $1 AND status = 'active'
            ORDER BY created_at DESC
            LIMIT 1
        """, client_id)
        
        if not subscription:
            return {
                "client_id": client_id,
                "has_active_subscription": False,
                "zones": [],
                "message": "У клиента нет активного абонемента"
            }
        
        # Парсим зоны из строки (предполагаем формат: "gym,pool,yoga")
        zones_str = subscription['zones'] or ""
        zones = [zone.strip() for zone in zones_str.split(',') if zone.strip()]
        
        return {
            "client_id": client_id,
            "has_active_subscription": True,
            "subscription_id": subscription['id'],
            "zones": zones,
            "subscription_start": subscription['start_date'],
            "subscription_end": subscription['end_date']
        }

@app.post("/zones/add",
         status_code=201,
         summary="Добавить зону в абонемент клиента",
         description="Добавляет новую зону в существующий абонемент клиента")
async def add_zone_to_subscription(zone_request: ZonePurchaseRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            
            # 2. Проверяем клиента
            client = await conn.fetchrow(
                "SELECT id, full_name FROM clients.clients WHERE id = $1 AND is_active = TRUE",
                zone_request.client_id
            )
            
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            
            # 3. Получаем активный абонемент клиента
            subscription = await conn.fetchrow("""
                SELECT id, zones, status
                FROM subscriptions.subscriptions 
                WHERE client_id = $1 AND status = 'active'
                ORDER BY created_at DESC
                LIMIT 1
            """, zone_request.client_id)
            
            if not subscription:
                raise HTTPException(status_code=404, detail="У клиента нет активного абонемента")
            
            # 4. Проверяем, есть ли уже эта зона в абонементе
            current_zones_str = subscription['zones'] or ""
            current_zones = [zone.strip().lower() for zone in current_zones_str.split(',') if zone.strip()]
            
            zone_name_lower = zone_request.zone_name.strip().lower()
            
            if zone_name_lower in current_zones:
                raise HTTPException(
                    status_code=400, 
                    detail=f"У клиента уже есть доступ в зону '{zone_request.zone_name}'"
                )
            
            # 5. Добавляем новую зону
            if current_zones_str:
                updated_zones = f"{current_zones_str},{zone_request.zone_name}"
            else:
                updated_zones = zone_request.zone_name
            
            await conn.execute(
                "UPDATE subscriptions.subscriptions SET zones = $1 WHERE id = $2",
                updated_zones, subscription['id']
            )
            
            # 6. Создаем запись о предоставленной услуге
            provided_service = await conn.fetchrow("""
                INSERT INTO services.provided_services 
                (price, service_date, notes, created_at, subscription_id)
                VALUES ($1, CURRENT_TIMESTAMP, $2, CURRENT_TIMESTAMP, $3)
                RETURNING id
            """, 
                zone_request.price,
                f"Доступ в зону: {zone_request.zone_name}",
                zone_request.subscription_id  # Добавлен subscription_id
            )     

            # 7. Создаем запись об оплате
            payment = await conn.fetchrow("""
                INSERT INTO payments.payments 
                (client_id, subscription_id, amount, payment_type, 
                comment, payment_date, status, provided_serivce_id)
                VALUES ($1, $2, $3, $4, $5, CURRENT_TIMESTAMP, 'completed', $6)
                RETURNING id, payment_date
            """, 
                zone_request.client_id,
                zone_request.subscription_id,
                zone_request.price,
                'card',
                f"Пропуск в зону: {zone_request.zone_name}",
                provided_service['id']  # ID из предыдущей вставки в provided_services
            )       
                         
            # 8. Очищаем кеш
            redis_client.delete(f"payments:client:{zone_request.client_id}")
            redis_client.delete(f"services:client:{zone_request.client_id}")
            redis_client.delete(f"subscriptions:zones:{zone_request.client_id}")
            
            return {
                "subscription_id": subscription['id'],
                "provided_service_id": provided_service['id'],
                "payment_id": payment['id'],
                "service_name": f"Доступ в зону: {zone_request.zone_name}",
                "price": float(zone_request.price),
                "updated_zones": updated_zones,
                "payment_date": payment['payment_date'].isoformat()
            }


# ==================== ПЛАТЕЖИ ====================

@app.get("/payments/client/{client_id}",
         response_model=List[PaymentResponse],
         summary="Получить платежи клиента",
         description="Возвращает историю платежей указанного клиента")
async def get_client_payments(
    client_id: int,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0)
):
    cache_key = f"payments:client:{client_id}:{limit}:{offset}"
    cached = redis_client.get(cache_key)
    
    if cached:
        try:
            cached_data = json.loads(cached)
        except json.JSONDecodeError:
            try:
                cached_data = eval(cached)
            except:
                redis_client.delete(cache_key)
                cached_data = None
        
        if cached_data:
            result_list = []
            for item in cached_data:
                if isinstance(item, dict):
                    for date_field in ['payment_date', 'created_at', 'updated_at']:
                        if date_field in item and isinstance(item[date_field], str):
                            try:
                                item[date_field] = datetime.fromisoformat(item[date_field].replace('Z', '+00:00'))
                            except:
                                pass
                    
                    result_list.append(PaymentResponse(**item))
            
            return result_list
    
    async with app.state.pool.acquire() as conn:
        payments = await conn.fetch("""
            SELECT p.*, 
                   c.full_name as client_name,
                   s.name as service_name
            FROM payments.payments p
            LEFT JOIN clients.clients c ON p.client_id = c.id
            LEFT JOIN services.services s ON p.service_id = s.id
            WHERE p.client_id = $1
            ORDER BY p.payment_date DESC
            LIMIT $2 OFFSET $3
        """, client_id, limit, offset)
        
        total = await conn.fetchval(
            "SELECT COUNT(*) FROM payments.payments WHERE client_id = $1",
            client_id
        )
        
        result = [
            PaymentResponse(
                id=p['id'],
                client_id=p['client_id'],
                client_name=p['client_name'],
                subscription_id=p['subscription_id'],
                service_id=p['service_id'],
                service_name=p['service_name'],
                amount=float(p['amount']),
                payment_type=p['payment_type'],
                comment=p['comment'],
                payment_date=p['payment_date'],
                status=p['status']
            ) for p in payments
        ]
        
        try:
            serialized_data = json.dumps(
                [item.dict() for item in result],
                default=str
            )
            redis_client.setex(cache_key, 60, serialized_data)
        except Exception as e:
            print(f"Ошибка при сохранении платежей в кэш: {e}")
        
        return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)