from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel
from datetime import datetime, date
from typing import List, Optional
import asyncpg
import os
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

app = FastAPI()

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

@app.get("/")
def root():
    return {"service": "Employees Service", "status": "running"}

class EmployeeResponse(BaseModel):
    id: Optional[int] = None
    full_name: str
    phone: Optional[str] = None
    salary: Optional[float] = None
    position: Optional[ str] = None
    work_days: Optional[dict] = None
    created_at: Optional[datetime] = None

@app.on_event("startup")
async def startup():
    app.state.pool = await asyncpg.create_pool(DATABASE_URL)

# ==================== СОТРУДНИКИ ====================

@app.get("/employees",
         response_model=List[EmployeeResponse],
         summary="Получить список сотрудников",
         description="Возвращает список всех сотрудников фитнес-клуба")
async def get_employees():
    async with app.state.pool.acquire() as conn:
        query = await conn.fetch( "SELECT * FROM employees.employees")
        
        return [
                EmployeeResponse(
                    id=t['id'],
                    full_name=t['full_name'],
                    phone=t['phone'],
                    salary=t['salary'],
                    position=t['position'],
                    work_days=t['work_days'],
                    created_at=t['created_at']
                ) for t in query
        ]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
