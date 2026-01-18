from fastapi import FastAPI, HTTPException, Query, Request 
from pydantic import BaseModel, validator
from datetime import datetime, date, timedelta, timezone
from typing import List, Optional
from dateutil import tz
import asyncpg
import os
import redis
import json
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.encoders import jsonable_encoder
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, Counter, Histogram
import time

app = FastAPI()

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
    allow_methods=["*"],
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
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/2")

@app.get("/")
def root():
    return {"service": "Booking Service", "status": "running"}

class WorkoutCreate(BaseModel):
    workout_type: str
    employee_id: int
    start_time: datetime
    duration_minutes: int = 60
    notes: Optional[str] = None

    @validator('start_time')
    def ensure_timezone(cls, v):
        """Конвертируем время из локального в UTC для хранения в БД"""
        # Если время приходит как строка "2025-12-30T15:00:00.000Z"
        if v.tzinfo is None:
            # Предполагаем, что время на фронтенде в местном часовом поясе
            # Конвертируем в UTC
            local_tz = tz.gettz('Asia/Yekaterinburg') 
            v = v.replace(tzinfo=local_tz)
        
        # Конвертируем в UTC для хранения в БД
        return v.astimezone(timezone.utc)

class WorkoutResponse(BaseModel):
    id: int
    workout_type: str
    employee_id: int
    employee_name: Optional[str]
    client_id: int
    client_name: Optional[str]
    start_time: datetime
    end_time: datetime
    status: str
    notes: Optional[str]
    created_at: datetime

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)
    # Инициализируем Redis клиент
    app.state.redis_client = redis.from_url(REDIS_URL, decode_responses=True)

# ==================== РАСПИСАНИЕ ====================

@app.post("/schedule/workout",
          status_code=201,
          summary="Создать запись в расписании",
          description="Создание новой записи на тренировку для клиента")
async def create_workout(workout: WorkoutCreate, client_id: int = Query(...), service_id: Optional[int] = Query(None)):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем активный абонемент клиента
            active_subscription = await conn.fetchrow("""
                SELECT id FROM subscriptions.subscriptions 
                WHERE client_id = $1 
                AND status = 'active' 
                AND end_date >= CURRENT_DATE
                AND (entries_limit IS NULL OR entries_count < entries_limit)
            """, client_id)
            
            if not active_subscription:
                raise HTTPException(
                    status_code=400,
                    detail="У клиента нет активного абонемента или превышен лимит посещений"
                )

            workout_start_utc = workout.start_time
            workout_start_naive = workout_start_utc.replace(tzinfo=None)
            
            # Проверяем занятость тренера - передаем naive datetime
            employee_busy = await conn.fetchrow("""
                SELECT COUNT(*) as count FROM schedule.workouts 
                WHERE employee_id = $1 
                AND start_time <= $2 AND end_time >= $2
                AND status != 'cancelled'
            """, workout.employee_id, workout_start_naive)
            
            if employee_busy and employee_busy['count'] > 0:
                raise HTTPException(
                    status_code=400, 
                    detail="Тренер занят в это время"
                )
            
            # Проверяем занятость клиента
            client_busy = await conn.fetchrow("""
                SELECT COUNT(*) as count FROM schedule.workouts 
                WHERE client_id = $1 
                AND start_time <= $2 AND end_time >= $2
                AND status != 'cancelled'
            """, client_id, workout_start_naive)
            
            if client_busy and client_busy['count'] > 0:
                raise HTTPException(
                    status_code=400, 
                    detail="Клиент уже записан на тренировку в это время"
                )
            
            # Вычисляем end_time
            end_time = workout_start_utc + timedelta(minutes=workout.duration_minutes)
            end_time_naive = end_time.replace(tzinfo=None)
            
            # Вставляем запись с service_id
            new_workout = await conn.fetchrow("""
                INSERT INTO schedule.workouts 
                (workout_type, employee_id, client_id, start_time, end_time, status, notes, created_at, service_id)
                VALUES ($1, $2, $3, $4, $5, 'scheduled', $6, CURRENT_TIMESTAMP, $7)
                RETURNING id, created_at
            """, workout.workout_type, workout.employee_id, 
               client_id, workout_start_naive, end_time_naive, workout.notes, service_id)
            
            # Получаем имена для ответа
            employee = await conn.fetchrow(
                "SELECT full_name FROM employees.employees WHERE id = $1",
                workout.employee_id
            )
            
            client = await conn.fetchrow(
                "SELECT full_name FROM clients.clients WHERE id = $1",
                client_id
            )
            
            # Получаем информацию об услуге, если service_id указан
            service_info = None
            if service_id:
                service_info = await conn.fetchrow(
                    "SELECT name, price, duration_minutes FROM services.services WHERE id = $1",
                    service_id
                )
            
            local_tz = tz.gettz('Asia/Yekaterinburg')
            start_time_local = workout_start_utc.astimezone(local_tz)
            end_time_local = end_time_naive.replace(tzinfo=timezone.utc).astimezone(local_tz)

            response_data = {
                "message": "Тренировка успешно запланирована",
                "workout_id": new_workout['id'],
                "workout_type": workout.workout_type,
                "employee_name": employee['full_name'] if employee else "Неизвестный тренер",
                "client_name": client['full_name'] if client else "Неизвестный клиент",
                "start_time": workout_start_utc.isoformat(),
                "end_time": end_time.isoformat(),
                "created_at": new_workout['created_at'].isoformat()
            }
            
            # Добавляем информацию об услуге, если она есть
            if service_info:
                response_data["service"] = {
                    "id": service_id,
                    "name": service_info['name'],
                    "price": float(service_info['price']) if service_info['price'] else 0.0,
                    "duration_minutes": service_info['duration_minutes']
                }
            
            return response_data

@app.get("/schedule/client/{client_id}",
         response_model=List[WorkoutResponse],
         summary="Получить расписание клиента",
         description="Возвращает все записи на тренировки указанного клиента")
async def get_client_schedule(
    client_id: int,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    status: Optional[str] = None
):
    cache_key = f"schedule:client:{client_id}:{date_from}:{date_to}:{status}"
    cached = app.state.redis_client.get(cache_key)

    if cached:
        # Безопасная десериализация из JSON
        try:
            cached_data = json.loads(cached)
            return [WorkoutResponse.parse_obj(item) for item in cached_data]
        except json.JSONDecodeError as e:
            # Если данные повреждены, игнорируем кэш
            app.logger.error(f"Ошибка десериализации кэша: {e}")
    
    async with app.state.pool.acquire() as conn:
        query = """
            SELECT 
                w.id,
                w.workout_type,
                w.employee_id,
                w.status,
                w.notes,
                w.created_at,
                w.service_id,
                w.client_id,
                w.start_time,
                w.end_time,
                e.full_name as employee_name,
                c.full_name as client_name
            FROM schedule.workouts w
            LEFT JOIN employees.employees e ON w.employee_id = e.id
            LEFT JOIN clients.clients c ON w.client_id = c.id
            WHERE w.client_id = $1
        """
        
        params = [client_id]
        param_counter = 2
        
        if date_from:
            query += f" AND w.start_time >= ${param_counter}::date"
            params.append(date_from)
            param_counter += 1
        
        if date_to:
            query += f" AND w.start_time < (${param_counter}::date + interval '1 day')"
            params.append(date_to)
            param_counter += 1
        
        if status:
            query += f" AND w.status = ${param_counter}"
            params.append(status)
        
        query += " ORDER BY w.start_time"
        
        workouts = await conn.fetch(query, *params)
        
        # Формируем ответ
        result = [
            WorkoutResponse(
                id=w['id'],
                workout_type=w['workout_type'],
                employee_id=w['employee_id'],
                employee_name=w['employee_name'],
                client_id=w['client_id'],
                client_name=w['client_name'],
                service_id=w['service_id'],
                start_time=w['start_time'],
                end_time=w['end_time'],
                status=w['status'],
                notes=w['notes'],
                created_at=w['created_at']
            ) for w in workouts
        ]
        
        # Сохраняем в кэш с использованием jsonable_encoder для корректной сериализации datetime
        # Используем json.dumps вместо str()
        cache_data = json.dumps(jsonable_encoder([item.dict() for item in result]))
        app.state.redis_client.setex(cache_key, 10, cache_data)
        
        return result

@app.post("/schedule/{workout_id}/cancel",
          summary="Отменить запись на тренировку",
          description="Отмена запланированной тренировки")
async def cancel_workout(workout_id: int, client_id: int = Query(...)):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Получаем информацию о тренировке
            workout = await conn.fetchrow("""
                SELECT w.*, e.full_name as employee_name
                FROM schedule.workouts w
                LEFT JOIN employees.employees e ON w.employee_id = e.id
                WHERE w.id = $1 AND w.client_id = $2
            """, workout_id, client_id)
            
            if not workout:
                raise HTTPException(status_code=404, detail="Тренировка не найдена или вы не являетесь ее участником")
            
            workout_start = workout['start_time']
            
            # Если время naive (без часового пояса), добавляем UTC
            if workout_start.tzinfo is None:
                workout_start_utc = workout_start.replace(tzinfo=timezone.utc)
            else:
                # Если уже aware, конвертируем в UTC
                workout_start_utc = workout_start.astimezone(timezone.utc)
            
            # Используем aware datetime.now() с часовым поясом UTC
            now_utc = datetime.now(timezone.utc)
            
            # Рассчитываем разницу времени
            time_until_workout = workout_start_utc - now_utc

            if time_until_workout.total_seconds() < 2 * 3600:  # 2 часа в секундах
                raise HTTPException(
                    status_code=400,
                    detail="Нельзя отменить тренировку менее чем за 2 часа до начала"
                )
            
            # Проверяем, не была ли тренировка уже отменена
            if workout['status'] == 'cancelled':
                raise HTTPException(
                    status_code=400,
                    detail="Тренировка уже отменена"
                )
            
            # Отменяем тренировку
            await conn.execute("""
                UPDATE schedule.workouts 
                SET status = 'cancelled'
                WHERE id = $1
            """, workout_id)
            
            return {
                "message": "Тренировка успешно отменена",
                "workout_id": workout_id,
                "workout_type": workout['workout_type'],
                "employee_name": workout['employee_name'],
                "original_time": workout_start_utc.isoformat()
            }

@app.get("/schedule/available-slots")
async def get_available_slots(
    employee_id: Optional[int] = None,
    date_from: date = Query(default_factory=lambda: date.today()),
    date_to: date = Query(default_factory=lambda: date.today() + timedelta(days=2))
):
    from dateutil import tz
    
    # Определяем часовой пояс Екатеринбурга
    ekaterinburg_tz = tz.gettz('Asia/Yekaterinburg')
    
    async with app.state.pool.acquire() as conn:
        # 1. Получаем тренеров (фильтр по позиции)
        if employee_id:
            employees = await conn.fetch(
                "SELECT id, full_name, position, work_days FROM employees.employees WHERE id = $1",
                employee_id
            )
        else:
            # Ищем любые позиции связанные с тренировками
            employees = await conn.fetch("""\
                SELECT id, full_name, position, work_days 
                FROM employees.employees 
                WHERE position ILIKE ANY(ARRAY['%тренер%', '%инструктор%', '%coach%', '%инстр%'])
                ORDER BY full_name
            """)
        
        if not employees:
            raise HTTPException(status_code=404, detail="Тренеры не найдены")
        
        available_slots = []
        # Используем локальное время для сравнения
        current_time_local = datetime.now(ekaterinburg_tz)

        for employee in employees:
            # 2. Получаем занятые слоты тренера
            booked_slots = await conn.fetch("""\
                SELECT start_time, end_time 
                FROM schedule.workouts 
                WHERE employee_id = $1 
                AND start_time >= $2::date 
                AND start_time < ($3::date + interval '1 day')
                AND status = 'scheduled'
                ORDER BY start_time
            """, employee['id'], date_from, date_to)
            
            # 3. Генерируем все возможные слоты
            current_date = date_from
            while current_date <= date_to:
                if current_date < current_time_local.date():
                    current_date += timedelta(days=1)
                    continue
                
                # Для сегодняшнего дня - фильтруем по времени
                is_today = current_date == current_time_local.date()

                # ВАЖНО: Игнорируем проверку work_days если NULL
                work_days_list = employee['work_days']
                
                # Если work_days NULL или пустой - считаем все дни рабочими
                if work_days_list is None:
                    is_working_day = True
                else:
                    # Проверяем формат work_days
                    day_of_week = current_date.strftime('%a').lower()
                    try:
                        # Пытаемся распарсить JSON
                        if isinstance(work_days_list, str):
                            parsed_days = json.loads(work_days_list)
                        else:
                            parsed_days = work_days_list
                        
                        if parsed_days and len(parsed_days) > 0:
                            is_working_day = day_of_week in parsed_days
                        else:
                            is_working_day = True  # Пустой список = все дни
                    except:
                        # Если не JSON, считаем все дни рабочими
                        is_working_day = True
                
                if is_working_day:
                    for hour in range(8, 21, 3):
                        # Создаем слот в локальном времени
                        slot_start_local = datetime.combine(current_date, datetime.min.time()) + timedelta(hours=hour)
                        slot_start_local = slot_start_local.replace(tzinfo=ekaterinburg_tz)
                        
                        # ФИЛЬТР ПРОШЕДШИХ СЛОТОВ ДЛЯ СЕГОДНЯ
                        if is_today and slot_start_local < current_time_local:
                            continue  # Пропускаем прошедшие слоты
                        
                        # Конвертируем в UTC для проверки в БД
                        slot_start_utc = slot_start_local.astimezone(timezone.utc)
                        slot_end_utc = slot_start_utc + timedelta(hours=2)
                        
                        # Проверяем не занят ли слот
                        slot_available = True
                        for booked in booked_slots:
                            booked_start = booked['start_time']
                            booked_end = booked['end_time']
                            
                            # Проверяем, является ли время из БД aware или naive
                            if booked_start.tzinfo is None:
                                # Если naive, считаем что это UTC
                                booked_start_utc = booked_start.replace(tzinfo=timezone.utc)
                                booked_end_utc = booked_end.replace(tzinfo=timezone.utc)
                            else:
                                # Если aware, конвертируем в UTC
                                booked_start_utc = booked_start.astimezone(timezone.utc)
                                booked_end_utc = booked_end.astimezone(timezone.utc)
                            
                            # Проверка пересечения интервалов
                            if (slot_start_utc < booked_end_utc and slot_end_utc > booked_start_utc):
                                slot_available = False
                                break
                        
                        if slot_available:
                            slot_end_local = slot_start_local + timedelta(hours=2)
                            
                            available_slots.append({
                                "employee_id": employee['id'],
                                "employee_name": employee['full_name'],
                                "employee_position": employee['position'],
                                "start_time": slot_start_local.isoformat(),  # Возвращаем в локальном времени
                                "end_time": slot_end_local.isoformat(),      # Возвращаем в локальном времени
                                "date": current_date.isoformat(),
                                "time": f"{hour:02d}:00 - {hour+2:02d}:00",
                                "workout_type": "Персональная тренировка"
                            })
                
                current_date += timedelta(days=1)
        
        return {
            "available_slots": available_slots,
            "total_slots": len(available_slots),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat()
        }

@app.post("/schedule/update-workout-statuses",
          summary="Обновить статусы тренировок и прошедшие тренировки",
          description="""Автоматическое обновление статусов тренировок на основе текущего времени
                      и обновление статусов прошедших тренировок с увеличением счетчика посещений""")
async def update_workout_statuses():
    """
    Автоматически обновляет статусы тренировок:
    - Тренировки, которые начались -> статус 'active'
    - Тренировки, которые закончились -> статус 'completed'
    - Прошедшие тренировки со статусом 'scheduled' -> статус 'completed' с увеличением счетчика посещений
    """
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            now_naive = datetime.utcnow()
            all_updated_workouts = []
            all_started_ids = []
            all_ended_ids = []
            updated_subscriptions = []
            
            # ===== 1. Обновляем тренировки, которые начались (становятся 'active') =====
            started_workouts = await conn.fetch("""
                SELECT id, status, start_time
                FROM schedule.workouts 
                WHERE status = 'scheduled' 
                AND start_time <= $1
                AND end_time > $1
                ORDER BY start_time
            """, now_naive)
            
            for workout in started_workouts:
                try:
                    await conn.execute("""
                        UPDATE schedule.workouts 
                        SET status = 'active'
                        WHERE id = $1
                    """, workout['id'])
                    
                    all_started_ids.append(workout['id'])
                except Exception as e:
                    print(f"Ошибка обновления статуса тренировки {workout['id']}: {e}")
            
            # ===== 2. Обновляем ВСЕ тренировки, которые закончились =====
            ended_workouts = await conn.fetch("""
                SELECT 
                    w.id as workout_id,
                    w.status,
                    w.end_time,
                    w.client_id,
                    s.id as subscription_id,
                    s.entries_count,
                    s.entries_limit,
                    s.status as subscription_status
                FROM schedule.workouts w
                LEFT JOIN subscriptions.subscriptions s 
                    ON s.client_id = w.client_id 
                    AND s.status = 'active'
                    AND CURRENT_DATE BETWEEN s.start_date AND s.end_date
                WHERE w.status IN ('scheduled', 'active')
                AND w.end_time <= $1
                AND w.end_time >= CURRENT_TIMESTAMP - interval '7 days'
                AND w.client_id IS NOT NULL
                ORDER BY w.end_time
            """, now_naive)

            # Заменяем updated_past_ids на список для отслеживания завершенных тренировок из scheduled
            scheduled_to_completed_ids = []
            
            for workout in ended_workouts:
                try:
                    await conn.execute("""
                        UPDATE schedule.workouts 
                        SET status = 'completed'
                        WHERE id = $1
                    """, workout['workout_id'])

                    all_ended_ids.append(workout['workout_id'])
                    all_updated_workouts.append(workout['workout_id'])
                    
                    # Отслеживаем тренировки, которые были в статусе 'scheduled'
                    if workout['status'] == 'scheduled':
                        scheduled_to_completed_ids.append(workout['workout_id'])
                    
                    # Обновляем счетчик посещений (функционал из пункта 3)
                    if (workout['subscription_id'] and 
                        workout['subscription_status'] == 'active' and
                        workout['entries_count'] is not None and
                        workout['entries_limit'] is not None and
                        workout['entries_count'] < workout['entries_limit']):
                        
                        
                        await conn.execute("""
                            UPDATE subscriptions.subscriptions 
                            SET entries_count = entries_count + 1
                            WHERE id = $1
                            AND status = 'active'
                            AND entries_count < entries_limit
                            AND CURRENT_DATE BETWEEN start_date AND end_date
                        """, workout['subscription_id'])
                        
                        updated_sub = await conn.fetchrow("""
                            SELECT 
                                id, 
                                client_id, 
                                entries_count, 
                                entries_limit
                            FROM subscriptions.subscriptions 
                            WHERE id = $1
                        """, workout['subscription_id'])
                        
                        if updated_sub:
                            updated_subscriptions.append({
                                "subscription_id": updated_sub['id'],
                                "client_id": updated_sub['client_id'],
                                "entries_count": updated_sub['entries_count'],
                                "entries_limit": updated_sub['entries_limit'],
                                "updated": True
                            })
                    
                except Exception as e:
                    print(f"Ошибка обновления тренировки {workout['workout_id']}: {e}")

            # ===== 4. Очищаем кэш =====
            # Объединяем все ID обновленных тренировок
            all_updated_workout_ids = set(all_started_ids + all_ended_ids)
            
            for workout_id in all_updated_workout_ids:
                app.state.redis_client.delete(f"schedule:workout:{workout_id}")
            
            # Очищаем кэш подписок
            for sub_info in updated_subscriptions:
                app.state.redis_client.delete(f"subscriptions:client:{sub_info['client_id']}")
                app.state.redis_client.delete(f"subscriptions:subscription:{sub_info['subscription_id']}")
            
            # Очищаем кэш расписаний
            cursor = app.state.redis_client.scan_iter("schedule:client:*")
            for key in cursor:
                app.state.redis_client.delete(key)
            
            # ===== 5. Формируем результат =====
            return {
                "message": f"Обновлено тренировок: {len(all_updated_workout_ids)}, подписок: {len(updated_subscriptions)}",
                "started_count": len(all_started_ids),
                "ended_count": len(all_ended_ids),
                "scheduled_to_completed_count": len(scheduled_to_completed_ids),
                "subscriptions_updated_count": len(updated_subscriptions),
                "started_ids": all_started_ids,
                "ended_ids": all_ended_ids,
                "scheduled_to_completed_ids": scheduled_to_completed_ids,
                "updated_subscriptions": updated_subscriptions,
                "total_updated_workouts": len(all_updated_workout_ids),
                "timestamp": datetime.now(timezone.utc).isoformat()
            }

# ==================== ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ ====================

@app.get("/trainers-with-specializations",
         summary="Получить тренеров со специализациями",
         description="Возвращает список тренеров с их специализациями на основе должности")
async def get_trainers_with_specializations():
    async with app.state.pool.acquire() as conn:
        # Получаем всех тренеров
        employees = await conn.fetch("""
            SELECT id, full_name, position, work_days
            FROM employees.employees 
            WHERE position ILIKE ANY(ARRAY['%тренер%', '%инструктор%', '%coach%', '%инстр%'])
            ORDER BY full_name
        """)
        
        # Получаем все типы тренировок
        services = await conn.fetch("""
            SELECT id, name, type, description 
            FROM services.services 
            WHERE is_active = TRUE
        """)
        
        # Создаем маппинг специализаций на основе должности
        trainers_with_specializations = []
        for employee in employees:
            position_lower = employee['position'].lower()
            
            # Определяем специализации на основе должности
            specializations = []
            
            # Ключевые слова для различных специализаций
            specialization_keywords = {
                'плавание': ['плаван', 'swim', 'бассейн', 'pool'],
                'йога': ['йог', 'yoga', 'растяжк', 'стретчинг'],
                'силовой': ['силов', 'power', 'тяжел', 'weight', 'жим', 'присед'],
                'кардио': ['кардио', 'cardio', 'бег', 'run', 'велотренажер', 'тяжел']
            }
            
            # Проверяем ключевые слова в должности
            for spec, keywords in specialization_keywords.items():
                for keyword in keywords:
                    if keyword in position_lower:
                        specializations.append(spec)
                        break
            
            # Если не нашли специфичных специализаций, добавляем общую
            if not specializations:
                specializations.append('фитнес')
            
            trainers_with_specializations.append({
                "id": employee['id'],
                "full_name": employee['full_name'],
                "position": employee['position'],
                "work_days": employee['work_days'],
                "specializations": list(set(specializations))  # Убираем дубликаты
            })
        
        return trainers_with_specializations

@app.get("/workout-types",
         summary="Получить типы тренировок",
         description="Возвращает список доступных типов тренировок из базы данных")
async def get_workout_types():
    async with app.state.pool.acquire() as conn:
        workout_types = await conn.fetch("""
            SELECT 
                id,
                name,
                type,
                description,
                price,
                duration_minutes,
                is_active
            FROM services.services 
            WHERE is_active = TRUE
            ORDER BY name
        """)
        
        if not workout_types:
            return []
        
        # Добавляем ключевые слова для каждого типа тренировки
        result = []
        for wt in workout_types:
            name_lower = wt['name'].lower()
            description_lower = (wt['description'] or '').lower()
            
            # Определяем ключевые слова на основе названия и описания
            keywords = []
            
            # Общие ключевые слова для типов тренировок
            workout_keywords = {
                'плавание': ['плаван', 'swim', 'бассейн', 'pool', 'водн', 'water'],
                'йога': ['йог', 'yoga', 'медитац', 'расслаблен', 'дыхание'],
                'силовой': ['силов', 'power', 'тяжел', 'weight', 'гантел', 'штанга', 'жим', 'присед', 'становая'],
                'кардио': ['кардио', 'cardio', 'бег', 'run', 'ходьб', 'велотренажер', 'тяжел', 'эллипс'],
            }
            
            # Проверяем ключевые слова в названии и описании
            for keyword_type, keyword_list in workout_keywords.items():
                for keyword in keyword_list:
                    if (keyword in name_lower) or (keyword in description_lower):
                        keywords.append(keyword_type)
                        break
            
            # Убираем дубликаты
            keywords = list(set(keywords))
            
            # Если не нашли ключевых слов, определяем по названию
            if not keywords:
                # Простая проверка по названию
                if 'плаван' in name_lower or 'бассейн' in name_lower:
                    keywords.append('плавание')
                elif 'йог' in name_lower:
                    keywords.append('йога')
                elif 'кардио' in name_lower:
                    keywords.append('кардио')
                elif 'силов' in name_lower:
                    keywords.append('силовой')
                else:
                    keywords.append('фитнес')  # Общая категория по умолчанию
            
            result.append({
                "id": wt['id'],
                "name": wt['name'],
                "type": wt['type'],
                "description": wt['description'],
                "price": float(wt['price']) if wt['price'] else 0.0,
                "duration_minutes": wt['duration_minutes'],
                "is_active": wt['is_active'],
                "keywords": keywords
            })
        
        return result

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
