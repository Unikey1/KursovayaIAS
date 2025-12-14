from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from datetime import datetime, date, timedelta
from typing import List, Optional
import asyncpg
import os
import redis

app = FastAPI()

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_club")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/2")

@app.get("/")
def root():
    return {"service": "Booking Service", "status": "running"}

@app.get("/health")
def health_check():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

@app.get("/workout-types")
def get_workout_types():
    """Получить типы тренировок - ЭТОТ ENDPOINT ВЫ ИСКАЛИ!"""
    return [
        {"id": 1, "name": "Йога", "description": "Расслабляющая практика", "difficulty": "начальный"},
        {"id": 2, "name": "Кроссфит", "description": "Высокоинтенсивная тренировка", "difficulty": "продвинутый"},
        {"id": 3, "name": "Пилатес", "description": "Укрепление мышц кора", "difficulty": "средний"}
    ]

@app.get("/test")
def test():
    return {"message": "Booking service working!"}

    workout_type: str
    employee_id: int
    start_time: datetime
    duration_minutes: int = 60
    notes: Optional[str] = None

class WorkoutCreate(BaseModel):
    workout_type: str
    employee_id: int
    start_time: datetime
    duration_minutes: int = 60
    notes: Optional[str] = None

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

class EntryLogCreate(BaseModel):
    client_id: int
    zone_type: str
    subscription_id: Optional[int] = None

class EntryLogResponse(BaseModel):
    id: int
    client_id: int
    client_name: Optional[str]
    zone_type: str
    entry_time: datetime
    exit_time: Optional[datetime]
    is_entry: bool
    subscription_id: Optional[int]
    duration_minutes: Optional[int]

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ==================== РАСПИСАНИЕ ====================

@app.post("/schedule/workout",
          status_code=201,
          summary="Создать запись в расписании",
          description="Создание новой записи на тренировку для клиента")
async def create_workout(workout: WorkoutCreate, client_id: int = Query(...)):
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
            
            # Проверяем доступность тренера
            employee_busy = await conn.fetchrow("""
                SELECT COUNT(*) as count FROM schedule.workouts 
                WHERE employee_id = $1 
                AND start_time <= $2 AND end_time >= $2
                AND status != 'cancelled'
            """, workout.employee_id, workout.start_time)
            
            if employee_busy['count'] > 0:
                raise HTTPException(
                    status_code=400, 
                    detail="Тренер занят в это время"
                )
            
            # Проверяем доступность клиента
            client_busy = await conn.fetchrow("""
                SELECT COUNT(*) as count FROM schedule.workouts 
                WHERE client_id = $1 
                AND start_time <= $2 AND end_time >= $2
                AND status != 'cancelled'
            """, client_id, workout.start_time)
            
            if client_busy['count'] > 0:
                raise HTTPException(
                    status_code=400, 
                    detail="Клиент уже записан на тренировку в это время"
                )
            
            end_time = workout.start_time + timedelta(minutes=workout.duration_minutes)
            
            new_workout = await conn.fetchrow("""
                INSERT INTO schedule.workouts 
                (workout_type, employee_id, client_id, start_time, end_time, notes, status, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, 'scheduled', CURRENT_TIMESTAMP)
                RETURNING id, created_at
            """, workout.workout_type, workout.employee_id, 
               client_id, workout.start_time, end_time, workout.notes)
            
            # Получаем имена для ответа
            employee = await conn.fetchrow(
                "SELECT full_name FROM employees.employees WHERE id = $1",
                workout.employee_id
            )
            
            client = await conn.fetchrow(
                "SELECT full_name FROM clients.clients WHERE id = $1",
                client_id
            )
            
            # Очищаем кеш
            redis_client.delete(f"schedule:client:{client_id}")
            redis_client.delete(f"schedule:employee:{workout.employee_id}")
            
            return {
                "message": "Тренировка успешно запланирована",
                "workout_id": new_workout['id'],
                "workout_type": workout.workout_type,
                "employee_name": employee['full_name'] if employee else "Неизвестный тренер",
                "client_name": client['full_name'] if client else "Неизвестный клиент",
                "start_time": workout.start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "created_at": new_workout['created_at'].isoformat()
            }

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
    cached = redis_client.get(cache_key)
    
    if cached:
        return [WorkoutResponse.parse_raw(item) for item in eval(cached)]
    
    async with app.state.pool.acquire() as conn:
        query = """
            SELECT w.*, 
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
            query += f" AND w.start_time >= ${param_counter}"
            params.append(date_from)
            param_counter += 1
        
        if date_to:
            query += f" AND w.start_time < ${param_counter}"
            params.append(date_to + timedelta(days=1))
            param_counter += 1
        
        if status:
            query += f" AND w.status = ${param_counter}"
            params.append(status)
        
        query += " ORDER BY w.start_time"
        
        workouts = await conn.fetch(query, *params)
        
        result = [
            WorkoutResponse(
                id=w['id'],
                workout_type=w['workout_type'],
                employee_id=w['employee_id'],
                employee_name=w['employee_name'],
                client_id=w['client_id'],
                client_name=w['client_name'],
                start_time=w['start_time'],
                end_time=w['end_time'],
                status=w['status'],
                notes=w['notes'],
                created_at=w['created_at']
            ) for w in workouts
        ]
        
        redis_client.setex(cache_key, 180, str([item.dict() for item in result]))
        return result

@app.get("/schedule/employee/{employee_id}",
         response_model=List[WorkoutResponse],
         summary="Получить расписание сотрудника",
         description="Возвращает расписание тренировок для указанного сотрудника")
async def get_employee_schedule(
    employee_id: int,
    date_from: date = Query(default_factory=lambda: date.today()),
    date_to: date = Query(default_factory=lambda: date.today() + timedelta(days=7))
):
    async with app.state.pool.acquire() as conn:
        # Проверяем существование сотрудника
        employee = await conn.fetchrow(
            "SELECT full_name FROM employees.employees WHERE id = $1",
            employee_id
        )
        
        if not employee:
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        workouts = await conn.fetch("""
            SELECT w.*, c.full_name as client_name
            FROM schedule.workouts w
            LEFT JOIN clients.clients c ON w.client_id = c.id
            WHERE w.employee_id = $1 
            AND w.start_time >= $2 
            AND w.start_time < $3 + interval '1 day'
            ORDER BY w.start_time
        """, employee_id, date_from, date_to)
        
        return [
            WorkoutResponse(
                id=w['id'],
                workout_type=w['workout_type'],
                employee_id=w['employee_id'],
                employee_name=employee['full_name'],
                client_id=w['client_id'],
                client_name=w['client_name'],
                start_time=w['start_time'],
                end_time=w['end_time'],
                status=w['status'],
                notes=w['notes'],
                created_at=w['created_at']
            ) for w in workouts
        ]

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
            
            # Проверяем можно ли отменить (минимум за 2 часа до начала)
            time_until_workout = workout['start_time'] - datetime.now()
            if time_until_workout < timedelta(hours=2):
                raise HTTPException(
                    status_code=400,
                    detail="Нельзя отменить тренировку менее чем за 2 часа до начала"
                )
            
            # Отменяем тренировку
            await conn.execute("""
                UPDATE schedule.workouts 
                SET status = 'cancelled'
                WHERE id = $1
            """, workout_id)
            
            # Очищаем кеш
            redis_client.delete(f"schedule:client:{client_id}")
            redis_client.delete(f"schedule:employee:{workout['employee_id']}")
            
            return {
                "message": "Тренировка успешно отменена",
                "workout_id": workout_id,
                "workout_type": workout['workout_type'],
                "employee_name": workout['employee_name'],
                "original_time": workout['start_time'].isoformat()
            }

@app.get("/schedule/available-slots",
         summary="Получить доступные слоты для записи",
         description="Возвращает свободные временные слоты для записи на тренировки")
async def get_available_slots(
    employee_id: Optional[int] = None,
    date_from: date = Query(default_factory=lambda: date.today()),
    date_to: date = Query(default_factory=lambda: date.today() + timedelta(days=7))
):
    async with app.state.pool.acquire() as conn:
        # Получаем всех тренеров или конкретного
        if employee_id:
            employees = await conn.fetch(
                "SELECT id, full_name, position FROM employees.employees WHERE id = $1 AND is_active = TRUE",
                employee_id
            )
        else:
            employees = await conn.fetch(
                "SELECT id, full_name, position FROM employees.employees WHERE is_active = TRUE AND position LIKE '%тренер%' ORDER BY full_name"
            )
        
        if not employees:
            raise HTTPException(status_code=404, detail="Тренеры не найдены")
        
        # Предполагаем рабочий день с 8:00 до 22:00, слоты по 1 часу
        available_slots = []
        
        for employee in employees:
            # Получаем занятые слоты тренера
            booked_slots = await conn.fetch("""
                SELECT start_time, end_time 
                FROM schedule.workouts 
                WHERE employee_id = $1 
                AND start_time >= $2 
                AND start_time < $3 + interval '1 day'
                AND status = 'scheduled'
                ORDER BY start_time
            """, employee['id'], date_from, date_to)
            
            # Генерируем все возможные слоты
            current_date = date_from
            while current_date <= date_to:
                # Проверяем рабочий ли это день для сотрудника
                day_of_week = current_date.strftime('%a').lower()  # 'mon', 'tue', etc.
                
                # Получаем рабочие дни сотрудника
                employee_data = await conn.fetchrow(
                    "SELECT work_days FROM employees.employees WHERE id = $1",
                    employee['id']
                )
                
                if employee_data and day_of_week in employee_data['work_days']:
                    # Рабочие часы: с 8:00 до 22:00
                    for hour in range(8, 22):
                        slot_start = datetime.combine(current_date, datetime.min.time()) + timedelta(hours=hour)
                        slot_end = slot_start + timedelta(hours=1)
                        
                        # Проверяем не занят ли слот
                        slot_available = True
                        for booked in booked_slots:
                            if not (slot_end <= booked['start_time'] or slot_start >= booked['end_time']):
                                slot_available = False
                                break
                        
                        if slot_available:
                            available_slots.append({
                                "employee_id": employee['id'],
                                "employee_name": employee['full_name'],
                                "employee_position": employee['position'],
                                "start_time": slot_start.isoformat(),
                                "end_time": slot_end.isoformat(),
                                "date": current_date.isoformat(),
                                "time": f"{hour:02d}:00 - {hour+1:02d}:00"
                            })
                
                current_date += timedelta(days=1)
        
        return {
            "available_slots": available_slots,
            "total_slots": len(available_slots),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat()
        }

# ==================== СЧЕТЧИК ВХОДОВ ====================

@app.post("/access/entry",
          status_code=201,
          summary="Зарегистрировать вход клиента",
          description="Регистрация входа клиента в зону фитнес-клуба")
async def register_entry(entry_data: EntryLogCreate):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Проверяем клиента
            client = await conn.fetchrow(
                "SELECT id, full_name FROM clients.clients WHERE id = $1 AND is_active = TRUE",
                entry_data.client_id
            )
            
            if not client:
                raise HTTPException(status_code=404, detail="Клиент не найден")
            
            # Если указан абонемент - проверяем его
            if entry_data.subscription_id:
                subscription = await conn.fetchrow("""
                    SELECT * FROM subscriptions.subscriptions 
                    WHERE id = $1 AND client_id = $2 
                    AND status = 'active' AND end_date >= CURRENT_DATE
                """, entry_data.subscription_id, entry_data.client_id)
                
                if not subscription:
                    raise HTTPException(
                        status_code=400,
                        detail="Недействительный или просроченный абонемент"
                    )
                
                # Проверяем лимит посещений
                if (subscription['entries_limit'] is not None and 
                    subscription['entries_count'] >= subscription['entries_limit']):
                    raise HTTPException(
                        status_code=400,
                        detail="Превышен лимит посещений по абонементу"
                    )
                
                # Увеличиваем счетчик посещений
                await conn.execute("""
                    UPDATE subscriptions.subscriptions 
                    SET entries_count = entries_count + 1
                    WHERE id = $1
                """, entry_data.subscription_id)
            
            # Регистрируем вход
            entry_log = await conn.fetchrow("""
                INSERT INTO access.entry_logs 
                (client_id, zone_type, is_entry, subscription_id, entry_time)
                VALUES ($1, $2, TRUE, $3, CURRENT_TIMESTAMP)
                RETURNING id, entry_time
            """, entry_data.client_id, entry_data.zone_type, entry_data.subscription_id)
            
            # Очищаем кеш
            redis_client.delete(f"access:client:{entry_data.client_id}")
            
            return {
                "message": "Вход успешно зарегистрирован",
                "entry_id": entry_log['id'],
                "client_id": entry_data.client_id,
                "client_name": client['full_name'],
                "zone_type": entry_data.zone_type,
                "entry_time": entry_log['entry_time'].isoformat(),
                "subscription_id": entry_data.subscription_id
            }

@app.post("/access/exit/{entry_id}",
          summary="Зарегистрировать выход клиента",
          description="Регистрация выхода клиента из зоны фитнес-клуба")
async def register_exit(entry_id: int):
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Находим запись о входе
            entry_log = await conn.fetchrow("""
                SELECT * FROM access.entry_logs 
                WHERE id = $1 AND exit_time IS NULL AND is_entry = TRUE
            """, entry_id)
            
            if not entry_log:
                raise HTTPException(status_code=404, detail="Запись о входе не найдена или выход уже зарегистрирован")
            
            # Регистрируем выход
            await conn.execute("""
                UPDATE access.entry_logs 
                SET exit_time = CURRENT_TIMESTAMP
                WHERE id = $1
            """, entry_id)
            
            # Вычисляем время пребывания
            duration = (datetime.now() - entry_log['entry_time']).total_seconds() / 60
            
            return {
                "message": "Выход успешно зарегистрирован",
                "entry_id": entry_id,
                "client_id": entry_log['client_id'],
                "zone_type": entry_log['zone_type'],
                "entry_time": entry_log['entry_time'].isoformat(),
                "exit_time": datetime.now().isoformat(),
                "duration_minutes": round(duration, 1)
            }

@app.get("/access/client/{client_id}",
         response_model=List[EntryLogResponse],
         summary="Получить историю входов/выходов клиента",
         description="Возвращает историю посещений фитнес-клуба указанного клиента")
async def get_client_entries(
    client_id: int,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    zone_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0)
):
    cache_key = f"access:client:{client_id}:{date_from}:{date_to}:{zone_type}:{limit}:{offset}"
    cached = redis_client.get(cache_key)
    
    if cached:
        return [EntryLogResponse.parse_raw(item) for item in eval(cached)]
    
    async with app.state.pool.acquire() as conn:
        # Проверяем клиента
        client = await conn.fetchrow(
            "SELECT id, full_name FROM clients.clients WHERE id = $1",
            client_id
        )
        
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        
        query = """
            SELECT el.*, c.full_name as client_name,
                   EXTRACT(EPOCH FROM (el.exit_time - el.entry_time))/60 as duration_minutes
            FROM access.entry_logs el
            LEFT JOIN clients.clients c ON el.client_id = c.id
            WHERE el.client_id = $1
        """
        params = [client_id]
        param_counter = 2
        
        if date_from:
            query += f" AND el.entry_time >= ${param_counter}"
            params.append(date_from)
            param_counter += 1
        
        if date_to:
            query += f" AND el.entry_time < ${param_counter}"
            params.append(date_to + timedelta(days=1))
            param_counter += 1
        
        if zone_type:
            query += f" AND el.zone_type = ${param_counter}"
            params.append(zone_type)
            param_counter += 1
        
        query += " ORDER BY el.entry_time DESC LIMIT ${} OFFSET ${}".format(param_counter, param_counter + 1)
        params.extend([limit, offset])
        
        entries = await conn.fetch(query, *params)
        
        result = [
            EntryLogResponse(
                id=e['id'],
                client_id=e['client_id'],
                client_name=e['client_name'],
                zone_type=e['zone_type'],
                entry_time=e['entry_time'],
                exit_time=e['exit_time'],
                is_entry=e['is_entry'],
                subscription_id=e['subscription_id'],
                duration_minutes=float(e['duration_minutes']) if e['duration_minutes'] else None
            ) for e in entries
        ]
        
        redis_client.setex(cache_key, 300, str([item.dict() for item in result]))
        return result

@app.get("/access/stats/{client_id}",
         summary="Статистика посещений клиента",
         description="Возвращает статистическую информацию о посещениях клиента")
async def get_access_stats(
    client_id: int,
    start_date: date = Query(default_factory=lambda: date.today() - timedelta(days=30)),
    end_date: date = Query(default_factory=lambda: date.today())
):
    async with app.state.pool.acquire() as conn:
        # Проверяем клиента
        client = await conn.fetchrow(
            "SELECT id, full_name FROM clients.clients WHERE id = $1",
            client_id
        )
        
        if not client:
            raise HTTPException(status_code=404, detail="Клиент не найден")
        
        # Общая статистика
        total_stats = await conn.fetchrow("""
            SELECT 
                COUNT(*) as total_entries,
                COUNT(DISTINCT DATE(entry_time)) as distinct_days,
                AVG(EXTRACT(EPOCH FROM (exit_time - entry_time))/3600) as avg_hours_per_visit
            FROM access.entry_logs 
            WHERE client_id = $1 
            AND entry_time >= $2 
            AND entry_time < $3 + interval '1 day'
            AND is_entry = TRUE
            AND exit_time IS NOT NULL
        """, client_id, start_date, end_date)
        
        # Статистика по зонам
        zone_stats = await conn.fetch("""
            SELECT 
                zone_type,
                COUNT(*) as visit_count,
                AVG(EXTRACT(EPOCH FROM (exit_time - entry_time))/60) as avg_minutes
            FROM access.entry_logs 
            WHERE client_id = $1 
            AND entry_time >= $2 
            AND entry_time < $3 + interval '1 day'
            AND is_entry = TRUE
            AND exit_time IS NOT NULL
            GROUP BY zone_type
            ORDER BY visit_count DESC
        """, client_id, start_date, end_date)
        
        # Последние посещения
        recent_visits = await conn.fetch("""
            SELECT zone_type, entry_time, exit_time
            FROM access.entry_logs 
            WHERE client_id = $1 
            AND is_entry = TRUE
            ORDER BY entry_time DESC
            LIMIT 5
        """, client_id)
        
        return {
            "client_id": client_id,
            "client_name": client['full_name'],
            "period": {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat()
            },
            "statistics": {
                "total_visits": total_stats['total_entries'] or 0,
                "distinct_days": total_stats['distinct_days'] or 0,
                "average_hours_per_visit": round(float(total_stats['avg_hours_per_visit'] or 0), 2),
                "zone_breakdown": [
                    {
                        "zone_type": row['zone_type'],
                        "visit_count": row['visit_count'],
                        "average_minutes": round(float(row['avg_minutes'] or 0), 1)
                    } for row in zone_stats
                ]
            },
            "recent_visits": [
                {
                    "zone_type": visit['zone_type'],
                    "entry_time": visit['entry_time'].isoformat(),
                    "exit_time": visit['exit_time'].isoformat() if visit['exit_time'] else None
                } for visit in recent_visits
            ]
        }

@app.get("/access/currently-present",
         summary="Получить список клиентов в клубе",
         description="Возвращает список клиентов, которые находятся в клубе в данный момент")
async def get_currently_present_clients():
    async with app.state.pool.acquire() as conn:
        present_clients = await conn.fetch("""
            SELECT 
                el.client_id,
                c.full_name as client_name,
                el.zone_type,
                el.entry_time,
                el.subscription_id,
                s.name as subscription_name
            FROM access.entry_logs el
            JOIN clients.clients c ON el.client_id = c.id
            LEFT JOIN subscriptions.subscriptions sub ON el.subscription_id = sub.id
            LEFT JOIN subscriptions.subscription_types s ON sub.subscription_type_id = s.id
            WHERE el.is_entry = TRUE 
            AND el.exit_time IS NULL
            ORDER BY el.entry_time DESC
        """)
        
        return {
            "currently_present": [
                {
                    "client_id": row['client_id'],
                    "client_name": row['client_name'],
                    "zone_type": row['zone_type'],
                    "entry_time": row['entry_time'].isoformat(),
                    "minutes_inside": round((datetime.now() - row['entry_time']).total_seconds() / 60, 1),
                    "subscription_id": row['subscription_id'],
                    "subscription_name": row['subscription_name']
                } for row in present_clients
            ],
            "total_present": len(present_clients),
            "timestamp": datetime.now().isoformat()
        }

# ==================== ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ ====================

@app.get("/booking/workout-types",
         summary="Получить типы тренировок",
         description="Возвращает список доступных типов тренировок")
async def get_workout_types():
    # В реальном приложении это бы бралось из БД
    workout_types = [
        {"id": 1, "name": "Йога", "description": "Расслабляющая практика", "difficulty": "начальный"},
        {"id": 2, "name": "Кроссфит", "description": "Высокоинтенсивная тренировка", "difficulty": "продвинутый"},
        {"id": 3, "name": "Пилатес", "description": "Укрепление мышц кора", "difficulty": "средний"},
        {"id": 4, "name": "Силовая тренировка", "description": "Тренировка с весами", "difficulty": "средний"},
        {"id": 5, "name": "Кардио", "description": "Аэробная нагрузка", "difficulty": "начальный"},
        {"id": 6, "name": "Персональная тренировка", "description": "Индивидуальное занятие", "difficulty": "любой"},
        {"id": 7, "name": "Стретчинг", "description": "Растяжка и гибкость", "difficulty": "начальный"},
        {"id": 8, "name": "Функциональный тренинг", "description": "Развитие функциональной силы", "difficulty": "средний"}
    ]
    
    return workout_types

@app.get("/booking/zones",
         summary="Получить зоны клуба",
         description="Возвращает список зон фитнес-клуба")
async def get_club_zones():
    zones = [
        {"id": 1, "name": "Тренажерный зал", "type": "gym", "description": "Основной зал с тренажерами"},
        {"id": 2, "name": "Зал групповых занятий", "type": "group", "description": "Зал для групповых тренировок"},
        {"id": 3, "name": "Бассейн", "type": "pool", "description": "Плавательный бассейн"},
        {"id": 4, "name": "Спа-зона", "type": "spa", "description": "Зона отдыха и спа"},
        {"id": 5, "name": "Кардио-зона", "type": "cardio", "description": "Зона с кардиотренажерами"},
        {"id": 6, "name": "Зона свободных весов", "type": "weights", "description": "Зона со свободными весами"},
        {"id": 7, "name": "Боевой зал", "type": "martial", "description": "Зал для единоборств"},
        {"id": 8, "name": "Ресепшен", "type": "reception", "description": "Входная зона"}
    ]
    
    return zones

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
