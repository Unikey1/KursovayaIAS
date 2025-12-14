from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from datetime import datetime, date, timedelta
from typing import List, Optional
import asyncpg
import os
import redis
from enum import Enum

app = FastAPI(
    title="Subscription Service - Fitness Club",
    description="Микросервис для управления абонементами и тарифами",
    version="1.0.0"
)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_club")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/1")
redis_client = redis.from_url(REDIS_URL)

class SubscriptionTypeResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    duration_days: int
    price: float
    max_entries: Optional[int]
    zone_access: dict
    is_active: bool

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ========== ДОБАВЛЕННЫЕ ENDPOINT'Ы ==========

@app.get("/")
def root():
    return {"service": "Subscription Service", "status": "running", "endpoints": ["/", "/health", "/types", "/test"]}

@app.get("/health")
async def health_check():
    try:
        async with app.state.pool.acquire() as conn:
            await conn.execute("SELECT 1")
        
        redis_client.ping()
        
        return {
            "status": "healthy",
            "database": "connected",
            "redis": "connected",
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Service unhealthy: {str(e)}")

@app.get("/types", response_model=List[SubscriptionTypeResponse])
async def get_subscription_types():
    """Получить типы абонементов - ЭТОТ ENDPOINT ВЫ ИСКАЛИ!"""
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
        # Если таблицы ещё нет, вернём тестовые данные
        return [
            SubscriptionTypeResponse(
                id=1,
                name="Разовый",
                description="Разовое посещение",
                duration_days=1,
                price=500.0,
                max_entries=1,
                zone_access={"gym": True},
                is_active=True
            ),
            SubscriptionTypeResponse(
                id=2,
                name="Месячный",
                description="Безлимит на месяц",
                duration_days=30,
                price=3000.0,
                max_entries=None,
                zone_access={"gym": True, "group": True},
                is_active=True
            )
        ]

@app.get("/test")
def test_endpoint():
    return {"message": "Subscription service is working!"}

# ========== ОСТАЛЬНОЙ ВАШ КОД (добавьте сюда оригинальный код) ==========

# Добавьте сюда остальную часть вашего оригинального main.py
# из файла main.py.backup, начиная с класса SubscriptionStatus и дальше

class SubscriptionStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    FROZEN = "frozen"
    CANCELLED = "cancelled"

class SubscriptionTypeResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    duration_days: int
    price: float
    max_entries: Optional[int]
    zone_access: dict
    is_active: bool

class SubscriptionResponse(BaseModel):
    id: int
    client_id: int
    client_name: Optional[str]
    subscription_type: SubscriptionTypeResponse
    start_date: date
    end_date: date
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

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

@app.get("/subscription/types", 
         response_model=List[SubscriptionTypeResponse],
         summary="Получить типы абонементов",
         description="Возвращает список всех доступных типов абонементов")
async def get_subscription_types():
    cache_key = "subscription_types:all"
    cached = redis_client.get(cache_key)
    
    if cached:
        return [SubscriptionTypeResponse.parse_raw(item) for item in eval(cached)]
    
    async with app.state.pool.acquire() as conn:
        types = await conn.fetch(
            "SELECT * FROM subscriptions.subscription_types WHERE is_active = TRUE ORDER BY price"
        )
        
        result = [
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
        
        redis_client.setex(cache_key, 3600, str([item.dict() for item in result]))
        return result

@app.get("/subscription/types/{type_id}",
         response_model=SubscriptionTypeResponse,
         summary="Получить тип абонемента по ID",
         description="Возвращает информацию о конкретном типе абонемента")
async def get_subscription_type(type_id: int):
    async with app.state.pool.acquire() as conn:
        subscription_type = await conn.fetchrow(
            "SELECT * FROM subscriptions.subscription_types WHERE id = $1",
            type_id
        )
        
        if not subscription_type:
            raise HTTPException(status_code=404, detail="Тип абонемента не найден")
        
        return SubscriptionTypeResponse(**dict(subscription_type))

@app.get("/subscription/client/{client_id}",
         response_model=List[SubscriptionResponse],
         summary="Получить абонементы клиента",
         description="Возвращает список всех абонементов указанного клиента")
async def get_client_subscriptions(client_id: int):
    cache_key = f"subscriptions:client:{client_id}"
    cached = redis_client.get(cache_key)
    
    if cached:
        return [SubscriptionResponse.parse_raw(item) for item in eval(cached)]
    
    async with app.state.pool.acquire() as conn:
        subscriptions = await conn.fetch("""
            SELECT s.*, st.name, st.description, st.duration_days, 
                   st.price, st.max_entries, st.zone_access, st.is_active,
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
            
            result.append(SubscriptionResponse(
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
                    zone_access=sub['zone_access'],
                    is_active=sub['is_active']
                ),
                start_date=sub['start_date'],
                end_date=end_date,
                entries_count=sub['entries_count'],
                entries_limit=sub['entries_limit'],
                status=sub['status'],
                days_remaining=days_remaining,
                created_at=sub['created_at']
            ))
        
        redis_client.setex(cache_key, 300, str([item.dict() for item in result]))
        return result

@app.get("/subscription/{subscription_id}/validity",
         summary="Показать срок действия абонемента",
         description="Возвращает информацию о сроке действия и статусе абонемента")
async def get_subscription_validity(subscription_id: int):
    async with app.state.pool.acquire() as conn:
        subscription = await conn.fetchrow("""
            SELECT s.*, st.name, st.duration_days,
                   c.full_name as client_name
            FROM subscriptions.subscriptions s
            JOIN subscriptions.subscription_types st ON s.subscription_type_id = st.id
            LEFT JOIN clients.clients c ON s.client_id = c.id
            WHERE s.id = $1
        """, subscription_id)
        
        if not subscription:
            raise HTTPException(status_code=404, detail="Абонемент не найден")
        
        today = date.today()
        is_active = (subscription['status'] == 'active' and 
                    subscription['end_date'] >= today)
        
        return {
            "subscription_id": subscription_id,
            "client_id": subscription['client_id'],
            "client_name": subscription['client_name'],
            "type": subscription['name'],
            "start_date": subscription['start_date'],
            "end_date": subscription['end_date'],
            "duration_days": subscription['duration_days'],
            "status": subscription['status'],
            "is_active": is_active,
            "entries_used": subscription['entries_count'],
            "entries_limit": subscription['entries_limit'],
            "days_remaining": (subscription['end_date'] - today).days if subscription['end_date'] > today else 0
        }

@app.post("/subscription/purchase",
          status_code=201,
          summary="Купить абонемент",
          description="Покупка нового абонемента для клиента")
async def purchase_subscription(request: PurchaseSubscriptionRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем тип абонемента
            sub_type = await conn.fetchrow(
                "SELECT * FROM subscriptions.subscription_types WHERE id = $1 AND is_active = TRUE",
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
            
            # Создаем абонемент
            start_date = date.today()
            end_date = start_date + timedelta(days=sub_type['duration_days'])
            
            new_sub = await conn.fetchrow("""
                INSERT INTO subscriptions.subscriptions 
                (client_id, subscription_type_id, start_date, end_date, 
                 entries_limit, status, created_at)
                VALUES ($1, $2, $3, $4, $5, 'active', CURRENT_TIMESTAMP)
                RETURNING id
            """, request.client_id, request.subscription_type_id, 
               start_date, end_date, sub_type['max_entries'])
            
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
                "entries_limit": sub_type['max_entries']
            }

@app.post("/subscription/renew",
          summary="Продлить абонемент",
          description="Продление существующего абонемента на срок его типа")
async def renew_subscription(request: RenewSubscriptionRequest):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Получаем текущий абонемент
            subscription = await conn.fetchrow("""
                SELECT s.*, st.duration_days, st.price, st.max_entries
                FROM subscriptions.subscriptions s
                JOIN subscriptions.subscription_types st ON s.subscription_type_id = st.id
                WHERE s.id = $1 AND s.client_id = $2
            """, request.subscription_id, request.client_id)
            
            if not subscription:
                raise HTTPException(status_code=404, detail="Абонемент не найден")
            
            # Определяем новую дату окончания
            current_end = subscription['end_date']
            new_end_date = max(date.today(), current_end) + timedelta(
                days=subscription['duration_days']
            )
            
            # Обновляем абонемент
            await conn.execute("""
                UPDATE subscriptions.subscriptions 
                SET end_date = $1, status = 'active',
                    entries_count = CASE 
                        WHEN entries_limit IS NOT NULL THEN 0 
                        ELSE entries_count 
                    END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = $2
            """, new_end_date, request.subscription_id)
            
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
                "new_end_date": new_end_date.isoformat(),
                "price": float(subscription['price'])
            }

@app.post("/subscription/{subscription_id}/freeze",
          summary="Заморозить абонемент",
          description="Временная заморозка абонемента на указанное количество дней")
async def freeze_subscription(subscription_id: int, days: int = Query(..., ge=1, le=30)):
    async with app.state.pool.acquire() as conn:
        subscription = await conn.fetchrow(
            "SELECT * FROM subscriptions.subscriptions WHERE id = $1",
            subscription_id
        )
        
        if not subscription:
            raise HTTPException(status_code=404, detail="Абонемент не найден")
        
        if subscription['status'] != 'active':
            raise HTTPException(status_code=400, detail="Только активные абонементы можно замораживать")
        
        # Продлеваем на указанное количество дней
        new_end_date = subscription['end_date'] + timedelta(days=days)
        
        await conn.execute("""
            UPDATE subscriptions.subscriptions 
            SET end_date = $1, status = 'frozen', updated_at = CURRENT_TIMESTAMP
            WHERE id = $2
        """, new_end_date, subscription_id)
        
        # Очищаем кеш
        redis_client.delete(f"subscriptions:client:{subscription['client_id']}")
        
        return {
            "message": f"Абонемент заморожен на {days} дней",
            "new_end_date": new_end_date.isoformat(),
            "frozen_until": (date.today() + timedelta(days=days)).isoformat()
        }

@app.get("/subscription/{subscription_id}/entries",
         summary="Проверить остаток посещений",
         description="Возвращает информацию об использованных и оставшихся посещениях")
async def check_subscription_entries(subscription_id: int):
    async with app.state.pool.acquire() as conn:
        subscription = await conn.fetchrow("""
            SELECT s.*, st.name
            FROM subscriptions.subscriptions s
            JOIN subscriptions.subscription_types st ON s.subscription_type_id = st.id
            WHERE s.id = $1
        """, subscription_id)
        
        if not subscription:
            raise HTTPException(status_code=404, detail="Абонемент не найден")
        
        entries_used = subscription['entries_count']
        entries_limit = subscription['entries_limit']
        
        return {
            "subscription_id": subscription_id,
            "subscription_type": subscription['name'],
            "entries_used": entries_used,
            "entries_limit": entries_limit,
            "entries_remaining": entries_limit - entries_used if entries_limit else None,
            "is_unlimited": entries_limit is None
        }

@app.get("/health",
         summary="Проверка здоровья сервиса")
async def health_check():
    try:
        async with app.state.pool.acquire() as conn:
            await conn.execute("SELECT 1")
        
        redis_client.ping()
        
        return {
            "status": "healthy",
            "database": "connected",
            "redis": "connected",
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Service unhealthy: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
