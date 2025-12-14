from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from datetime import datetime, date, timedelta
from typing import List, Optional
import asyncpg
import os
import redis

app = FastAPI(
    title="Services & Payments Service - Fitness Club",
    description="Микросервис для управления услугами и платежами",
    version="1.0.0"
)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_club")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/3")
redis_client = redis.from_url(REDIS_URL)

class ServiceResponse(BaseModel):
    id: int
    name: str
    type: str
    description: Optional[str]
    price: float
    duration_minutes: Optional[int]
    is_active: bool

class ProvidedServiceCreate(BaseModel):
    service_id: int
    employee_id: int
    price: float
    service_date: datetime
    notes: Optional[str] = None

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
    payment_date: datetime
    status: str

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ==================== УСЛУГИ ====================

@app.get("/services",
         response_model=List[ServiceResponse],
         summary="Получить список услуг",
         description="Возвращает все доступные услуги фитнес-клуба")
async def get_services(
    service_type: Optional[str] = None,
    active_only: bool = True
):
    cache_key = f"services:all:{service_type}:{active_only}"
    cached = redis_client.get(cache_key)
    
    if cached:
        return [ServiceResponse.parse_raw(item) for item in eval(cached)]
    
    async with app.state.pool.acquire() as conn:
        query = "SELECT * FROM services.services"
        params = []
        
        if active_only:
            query += " WHERE is_active = TRUE"
        
        if service_type:
            if active_only:
                query += " AND type = $1"
            else:
                query += " WHERE type = $1"
            params.append(service_type)
        
        query += " ORDER BY name"
        
        services = await conn.fetch(query, *params)
        
        result = [
            ServiceResponse(
                id=s['id'],
                name=s['name'],
                type=s['type'],
                description=s['description'],
                price=float(s['price']),
                duration_minutes=s['duration_minutes'],
                is_active=s['is_active']
            ) for s in services
        ]
        
        redis_client.setex(cache_key, 3600, str([item.dict() for item in result]))
        return result

@app.get("/services/{service_id}",
         response_model=ServiceResponse,
         summary="Получить услугу по ID",
         description="Возвращает информацию о конкретной услуге")
async def get_service(service_id: int):
    async with app.state.pool.acquire() as conn:
        service = await conn.fetchrow(
            "SELECT * FROM services.services WHERE id = $1",
            service_id
        )
        
        if not service:
            raise HTTPException(status_code=404, detail="Услуга не найдена")
        
        return ServiceResponse(**dict(service))

@app.post("/services/provide",
          status_code=201,
          summary="Предоставить услугу клиенту",
          description="Создание записи о предоставленной услуге и соответствующего платежа")
async def provide_service(
    service_data: ProvidedServiceCreate,
    client_id: int = Query(...)
):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем существование услуги
            service = await conn.fetchrow(
                "SELECT * FROM services.services WHERE id = $1 AND is_active = TRUE",
                service_data.service_id
            )
            
            if not service:
                raise HTTPException(status_code=404, detail="Услуга не найдена или неактивна")
            
            # Проверяем клиента
            client = await conn.fetchrow(
                "SELECT id, full_name FROM clients.clients WHERE id = $1 AND is_active = TRUE",
                client_id
            )
            
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            
            # Проверяем сотрудника
            employee = await conn.fetchrow(
                "SELECT id, full_name FROM employees.employees WHERE id = $1",
                service_data.employee_id
            )
            
            if not employee:
                raise HTTPException(status_code=404, detail="Сотрудник не найден")
            
            # Создаем запись о предоставленной услуге
            provided_service = await conn.fetchrow("""
                INSERT INTO services.provided_services 
                (client_id, service_id, employee_id, price, service_date, notes, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, CURRENT_TIMESTAMP)
                RETURNING id
            """, client_id, service_data.service_id, 
               service_data.employee_id, service_data.price,
               service_data.service_date, service_data.notes)
            
            # Создаем запись об оплате
            payment = await conn.fetchrow("""
                INSERT INTO payments.payments 
                (client_id, service_id, amount, payment_type, comment, status, payment_date)
                VALUES ($1, $2, $3, $4, $5, 'completed', CURRENT_TIMESTAMP)
                RETURNING id, payment_date
            """, client_id, service_data.service_id, 
               service_data.price, 'card', 
               f"Услуга: {service['name']} - {employee['full_name']}")
            
            # Очищаем кеш
            redis_client.delete(f"payments:client:{client_id}")
            redis_client.delete(f"services:client:{client_id}")
            
            return {
                "message": "Услуга успешно оказана",
                "provided_service_id": provided_service['id'],
                "payment_id": payment['id'],
                "service_name": service['name'],
                "employee_name": employee['full_name'],
                "client_name": client['full_name'],
                "price": float(service_data.price),
                "service_date": service_data.service_date.isoformat(),
                "payment_date": payment['payment_date'].isoformat()
            }

@app.get("/services/client/{client_id}",
         summary="Получить услуги клиента",
         description="Возвращает историю оказанных услуг для указанного клиента")
async def get_client_services(
    client_id: int,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None
):
    async with app.state.pool.acquire() as conn:
        query = """
            SELECT ps.*, s.name as service_name, s.type,
                   e.full_name as employee_name, c.full_name as client_name
            FROM services.provided_services ps
            JOIN services.services s ON ps.service_id = s.id
            LEFT JOIN employees.employees e ON ps.employee_id = e.id
            LEFT JOIN clients.clients c ON ps.client_id = c.id
            WHERE ps.client_id = $1
        """
        params = [client_id]
        param_counter = 2
        
        if date_from:
            query += f" AND ps.service_date >= ${param_counter}"
            params.append(date_from)
            param_counter += 1
        
        if date_to:
            query += f" AND ps.service_date < ${param_counter}"
            params.append(date_to + timedelta(days=1))
            param_counter += 1
        
        query += " ORDER BY ps.service_date DESC"
        
        services = await conn.fetch(query, *params)
        
        return [
            {
                "id": s['id'],
                "service_id": s['service_id'],
                "service_name": s['service_name'],
                "service_type": s['type'],
                "employee_id": s['employee_id'],
                "employee_name": s['employee_name'],
                "client_name": s['client_name'],
                "price": float(s['price']),
                "service_date": s['service_date'].isoformat(),
                "notes": s['notes'],
                "created_at": s['created_at'].isoformat()
            } for s in services
        ]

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
        return [PaymentResponse.parse_raw(item) for item in eval(cached)]
    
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
        
        redis_client.setex(cache_key, 300, str([item.dict() for item in result]))
        
        return result

@app.post("/payments/create",
          status_code=201,
          summary="Создать платеж",
          description="Создание новой записи о платеже")
async def create_payment(
    client_id: int,
    amount: float = Query(..., gt=0),
    payment_type: str = Query("card"),
    comment: Optional[str] = None,
    subscription_id: Optional[int] = None,
    service_id: Optional[int] = None
):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем клиента
            client = await conn.fetchrow(
                "SELECT id, full_name FROM clients.clients WHERE id = $1",
                client_id
            )
            
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            
            # Если указан subscription_id - проверяем его
            if subscription_id:
                subscription = await conn.fetchrow(
                    "SELECT id FROM subscriptions.subscriptions WHERE id = $1 AND client_id = $2",
                    subscription_id, client_id
                )
                
                if not subscription:
                    raise HTTPException(status_code=404, detail="Абонемент не найден")
            
            # Если указан service_id - проверяем его
            if service_id:
                service = await conn.fetchrow(
                    "SELECT id FROM services.services WHERE id = $1",
                    service_id
                )
                
                if not service:
                    raise HTTPException(status_code=404, detail="Услуга не найдена")
            
            # Создаем платеж
            payment = await conn.fetchrow("""
                INSERT INTO payments.payments 
                (client_id, subscription_id, service_id, amount, 
                 payment_type, comment, status, payment_date)
                VALUES ($1, $2, $3, $4, $5, $6, 'completed', CURRENT_TIMESTAMP)
                RETURNING id, payment_date
            """, client_id, subscription_id, service_id, 
               amount, payment_type, comment)
            
            # Очищаем кеш
            redis_client.delete(f"payments:client:{client_id}")
            
            return {
                "message": "Платеж успешно создан",
                "payment_id": payment['id'],
                "client_name": client['full_name'],
                "amount": amount,
                "payment_type": payment_type,
                "payment_date": payment['payment_date'].isoformat(),
                "comment": comment
            }

@app.get("/payments/stats/{client_id}",
         summary="Статистика платежей клиента",
         description="Возвращает статистическую информацию по платежам клиента")
async def get_payment_stats(client_id: int):
    async with app.state.pool.acquire() as conn:
        stats = await conn.fetchrow("""
            SELECT 
                COUNT(*) as total_payments,
                SUM(amount) as total_amount,
                MIN(payment_date) as first_payment,
                MAX(payment_date) as last_payment,
                AVG(amount) as average_payment
            FROM payments.payments 
            WHERE client_id = $1 AND status = 'completed'
        """, client_id)
        
        by_type = await conn.fetch("""
            SELECT payment_type, COUNT(*) as count, SUM(amount) as total
            FROM payments.payments 
            WHERE client_id = $1 AND status = 'completed'
            GROUP BY payment_type
        """, client_id)
        
        return {
            "client_id": client_id,
            "total_payments": stats['total_payments'] or 0,
            "total_amount": float(stats['total_amount'] or 0),
            "first_payment": stats['first_payment'],
            "last_payment": stats['last_payment'],
            "average_payment": float(stats['average_payment'] or 0),
            "payments_by_type": [
                {
                    "payment_type": row['payment_type'],
                    "count": row['count'],
                    "total": float(row['total'] or 0)
                } for row in by_type
            ]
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
