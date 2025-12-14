from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from datetime import datetime, date
from typing import List, Optional
import asyncpg
import os
app = FastAPI()

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fitness_admin:fitness_secret@postgres:5432/fitness_club")

@app.get("/")
def root():
    return {"service": "Employees Service", "status": "running"}

@app.get("/health")
def health_check():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

@app.get("/")
def get_employees():
    """Получить сотрудников - ЭТОТ ENDPOINT ВЫ ИСКАЛИ!"""
    return [
        {"id": 1, "full_name": "Иванов Иван", "position": "Тренер"},
        {"id": 2, "full_name": "Петрова Анна", "position": "Инструктор по йоге"},
        {"id": 3, "full_name": "Сидоров Алексей", "position": "Массажист"}
    ]

@app.get("/test")
def test():
    return {"message": "Employees service working!"}

    salary: float
    position: str
    specialization: Optional[str]
    bio: Optional[str]
    work_days: dict
    is_active: bool
    created_at: datetime


class EmployeeResponse(BaseModel):
    id: int
    full_name: str
    phone: str
    salary: float
    position: str
    specialization: Optional[str]
    bio: Optional[str]
    work_days: dict
    is_active: bool
    created_at: datetime

class EmployeeCreate(BaseModel):
    full_name: str
    phone: str
    salary: float
    position: str
    specialization: Optional[str] = None
    bio: Optional[str] = None
    work_days: dict

class EmployeeUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    salary: Optional[float] = None
    position: Optional[str] = None
    specialization: Optional[str] = None
    bio: Optional[str] = None
    work_days: Optional[dict] = None
    is_active: Optional[bool] = None

class WorkScheduleResponse(BaseModel):
    employee_id: int
    full_name: str
    position: str
    work_days: List[str]
    work_days_dict: dict

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ==================== СОТРУДНИКИ ====================

@app.get("/employees",
         response_model=List[EmployeeResponse],
         summary="Получить список сотрудников",
         description="Возвращает список всех сотрудников фитнес-клуба")
async def get_employees(
    position: Optional[str] = None,
    active_only: bool = True,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0)
):
    async with app.state.pool.acquire() as conn:
        query = "SELECT * FROM employees.employees"
        params = []
        conditions = []
        
        if active_only:
            conditions.append("is_active = TRUE")
        
        if position:
            conditions.append("position = $1")
            params.append(position)
        
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        
        query += " ORDER BY full_name LIMIT $2 OFFSET $3"
        
        if position:
            params.extend([limit, offset])
        else:
            params = [limit, offset]
        
        employees = await conn.fetch(query, *params)
        
        total = await conn.fetchval(
            "SELECT COUNT(*) FROM employees.employees" + 
            (" WHERE " + " AND ".join(conditions) if conditions else ""),
            *([position] if position else [])
        )
        
        return {
            "employees": [
                EmployeeResponse(
                    id=e['id'],
                    full_name=e['full_name'],
                    phone=e['phone'],
                    salary=float(e['salary']),
                    position=e['position'],
                    specialization=e['specialization'],
                    bio=e['bio'],
                    work_days=e['work_days'],
                    is_active=e['is_active'],
                    created_at=e['created_at']
                ) for e in employees
            ],
            "total": total,
            "limit": limit,
            "offset": offset
        }

@app.get("/employees/{employee_id}",
         response_model=EmployeeResponse,
         summary="Получить информацию о сотруднике",
         description="Возвращает полную информацию о сотруднике по ID")
async def get_employee(employee_id: int):
    async with app.state.pool.acquire() as conn:
        employee = await conn.fetchrow(
            "SELECT * FROM employees.employees WHERE id = $1",
            employee_id
        )
        
        if not employee:
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        return EmployeeResponse(**dict(employee))

@app.post("/employees",
          response_model=EmployeeResponse,
          status_code=201,
          summary="Создать нового сотрудника",
          description="Добавление нового сотрудника в систему")
async def create_employee(employee: EmployeeCreate):
    async with app.state.pool.acquire() as conn:
        try:
            new_employee = await conn.fetchrow("""
                INSERT INTO employees.employees 
                (full_name, phone, salary, position, specialization, bio, work_days, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, CURRENT_TIMESTAMP)
                RETURNING *
            """, employee.full_name, employee.phone, employee.salary,
               employee.position, employee.specialization, employee.bio, employee.work_days)
            
            return EmployeeResponse(**dict(new_employee))
            
        except asyncpg.exceptions.UniqueViolationError:
            raise HTTPException(status_code=400, detail="Номер телефона уже используется")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

@app.put("/employees/{employee_id}",
         response_model=EmployeeResponse,
         summary="Обновить информацию о сотруднике",
         description="Обновление данных сотрудника")
async def update_employee(employee_id: int, update_data: EmployeeUpdate):
    async with app.state.pool.acquire() as conn:
        # Проверяем существование сотрудника
        existing = await conn.fetchrow(
            "SELECT id FROM employees.employees WHERE id = $1",
            employee_id
        )
        
        if not existing:
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        # Собираем поля для обновления
        update_fields = {}
        
        if update_data.full_name is not None:
            update_fields['full_name'] = update_data.full_name
        if update_data.phone is not None:
            update_fields['phone'] = update_data.phone
        if update_data.salary is not None:
            update_fields['salary'] = update_data.salary
        if update_data.position is not None:
            update_fields['position'] = update_data.position
        if update_data.specialization is not None:
            update_fields['specialization'] = update_data.specialization
        if update_data.bio is not None:
            update_fields['bio'] = update_data.bio
        if update_data.work_days is not None:
            update_fields['work_days'] = update_data.work_days
        if update_data.is_active is not None:
            update_fields['is_active'] = update_data.is_active
        
        if not update_fields:
            raise HTTPException(status_code=400, detail="Нет данных для обновления")
        
        set_clause = ", ".join([f"{k} = ${i+2}" for i, k in enumerate(update_fields.keys())])
        query = f"""
            UPDATE employees.employees 
            SET {set_clause}
            WHERE id = $1
            RETURNING *
        """
        
        try:
            updated = await conn.fetchrow(
                query,
                employee_id,
                *update_fields.values()
            )
            
            return EmployeeResponse(**dict(updated))
            
        except asyncpg.exceptions.UniqueViolationError:
            raise HTTPException(status_code=400, detail="Номер телефона уже используется")

@app.delete("/employees/{employee_id}",
           summary="Удалить сотрудника",
           description="Деактивация сотрудника (мягкое удаление)")
async def delete_employee(employee_id: int):
    async with app.state.pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE employees.employees SET is_active = FALSE WHERE id = $1",
            employee_id
        )
        
        if result == "UPDATE 0":
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        return {"message": "Сотрудник успешно деактивирован"}

# ==================== РАБОЧИЕ ДНИ И РАСПИСАНИЕ ====================

@app.get("/employees/{employee_id}/schedule",
         response_model=WorkScheduleResponse,
         summary="Показать рабочие дни сотрудника",
         description="Возвращает информацию о рабочих днях и графике сотрудника")
async def get_employee_work_schedule(employee_id: int):
    async with app.state.pool.acquire() as conn:
        employee = await conn.fetchrow(
            "SELECT id, full_name, position, work_days FROM employees.employees WHERE id = $1",
            employee_id
        )
        
        if not employee:
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        # Конвертируем дни недели
        day_map = {
            'mon': 'Понедельник',
            'tue': 'Вторник', 
            'wed': 'Среда',
            'thu': 'Четверг',
            'fri': 'Пятница',
            'sat': 'Суббота',
            'sun': 'Воскресенье'
        }
        
        work_days_list = [day_map.get(day, day) for day in employee['work_days']]
        
        return WorkScheduleResponse(
            employee_id=employee['id'],
            full_name=employee['full_name'],
            position=employee['position'],
            work_days=work_days_list,
            work_days_dict=employee['work_days']
        )

@app.get("/employees/positions",
         summary="Получить список должностей",
         description="Возвращает уникальные должности сотрудников")
async def get_positions():
    async with app.state.pool.acquire() as conn:
        positions = await conn.fetch(
            "SELECT DISTINCT position FROM employees.employees WHERE is_active = TRUE ORDER BY position"
        )
        
        return [row['position'] for row in positions]

@app.get("/employees/by-position/{position}",
         response_model=List[EmployeeResponse],
         summary="Получить сотрудников по должности",
         description="Возвращает список сотрудников определенной должности")
async def get_employees_by_position(position: str):
    async with app.state.pool.acquire() as conn:
        employees = await conn.fetch(
            "SELECT * FROM employees.employees WHERE position = $1 AND is_active = TRUE ORDER BY full_name",
            position
        )
        
        return [
            EmployeeResponse(
                id=e['id'],
                full_name=e['full_name'],
                phone=e['phone'],
                salary=float(e['salary']),
                position=e['position'],
                specialization=e['specialization'],
                bio=e['bio'],
                work_days=e['work_days'],
                is_active=e['is_active'],
                created_at=e['created_at']
            ) for e in employees
        ]

@app.get("/employees/{employee_id}/workload",
         summary="Получить загруженность сотрудника",
         description="Возвращает информацию о текущей загруженности сотрудника")
async def get_employee_workload(
    employee_id: int,
    start_date: date = Query(...),
    end_date: date = Query(...)
):
    async with app.state.pool.acquire() as conn:
        # Проверяем существование сотрудника
        employee = await conn.fetchrow(
            "SELECT full_name, position FROM employees.employees WHERE id = $1",
            employee_id
        )
        
        if not employee:
            raise HTTPException(status_code=404, detail="Сотрудник не найден")
        
        # Получаем запланированные тренировки
        workouts = await conn.fetch("""
            SELECT COUNT(*) as total_workouts,
                   SUM(EXTRACT(EPOCH FROM (end_time - start_time))/3600) as total_hours
            FROM schedule.workouts 
            WHERE employee_id = $1 
            AND start_time >= $2 
            AND start_time < $3 + interval '1 day'
            AND status = 'scheduled'
        """, employee_id, start_date, end_date)
        
        # Получаем предоставленные услуги
        services = await conn.fetch("""
            SELECT COUNT(*) as total_services,
                   SUM(price) as total_revenue
            FROM services.provided_services 
            WHERE employee_id = $1 
            AND service_date >= $2 
            AND service_date < $3 + interval '1 day'
        """, employee_id, start_date, end_date)
        
        return {
            "employee_id": employee_id,
            "full_name": employee['full_name'],
            "position": employee['position'],
            "period": {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat()
            },
            "workload": {
                "total_workouts": workouts[0]['total_workouts'] or 0,
                "total_hours": float(workouts[0]['total_hours'] or 0),
                "total_services": services[0]['total_services'] or 0,
                "total_revenue": float(services[0]['total_revenue'] or 0)
            }
        }

@app.get("/health",
         summary="Проверка здоровья сервиса")
async def health_check():
    try:
        async with app.state.pool.acquire() as conn:
            await conn.execute("SELECT 1")
        
        return {
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.utcnow().isoformat()
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Service unhealthy: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
