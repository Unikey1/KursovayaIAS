import React, { useState, useEffect } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, Link } from 'react-router-dom';
import axios from 'axios';


// Настройка axios
axios.defaults.baseURL = 'http://localhost:8080';

// Компоненты
const Login = () => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    try {
      const response = await axios.post('/auth/login', {
        email,
        password
      });
      localStorage.setItem('token', response.data.access_token);
      localStorage.setItem('user', JSON.stringify(response.data.client));
      window.location.href = '/dashboard';
    } catch (err) {
      setError('Ошибка авторизации. Проверьте email и пароль.');
    }
  };

  return (
    <div className="auth-container">
      <h2>Вход в личный кабинет</h2>
      {error && <div className="error">{error}</div>}
      <form onSubmit={handleSubmit}>
        <input
          type="email"
          placeholder="Email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
        />
        <input
          type="password"
          placeholder="Пароль"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
        <button type="submit">Войти</button>
      </form>
      <p>
        Нет аккаунта? <Link to="/register">Зарегистрироваться</Link>
      </p>
    </div>
  );
};

const Register = () => {
  const [formData, setFormData] = useState({
    full_name: '',
    phone: '',
    email: '',
    password: ''
  });
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const handleChange = (e) => {
    setFormData({
      ...formData,
      [e.target.name]: e.target.value
    });
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    try {
      const response = await axios.post('/auth/register', formData);
      setSuccess('Регистрация успешна! Теперь вы можете войти.');
      setError('');
      setTimeout(() => {
        window.location.href = '/login';
      }, 2000);
    } catch (err) {
      setError(err.response?.data?.detail || 'Ошибка регистрации');
    }
  };

  return (
    <div className="auth-container">
      <h2>Регистрация</h2>
      {error && <div className="error">{error}</div>}
      {success && <div className="success">{success}</div>}
      <form onSubmit={handleSubmit}>
        <input
          name="full_name"
          placeholder="ФИО"
          value={formData.full_name}
          onChange={handleChange}
          required
        />
        <input
          name="phone"
          placeholder="Телефон (+7XXXXXXXXXX)"
          value={formData.phone}
          onChange={handleChange}
          required
        />
        <input
          name="email"
          type="email"
          placeholder="Email"
          value={formData.email}
          onChange={handleChange}
          required
        />
        <input
          name="password"
          type="password"
          placeholder="Пароль"
          value={formData.password}
          onChange={handleChange}
          required
        />
        <button type="submit">Зарегистрироваться</button>
      </form>
      <p>
        Уже есть аккаунт? <Link to="/login">Войти</Link>
      </p>
    </div>
  );
};

const Dashboard = () => {
  const [user, setUser] = useState(null);
  const [subscription, setSubscription] = useState(null);
  const [workouts, setWorkouts] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const token = localStorage.getItem('token');
    const savedUser = localStorage.getItem('user');
    
    if (!token || !savedUser) {
      window.location.href = '/login';
      return;
    }

    setUser(JSON.parse(savedUser));
    axios.defaults.headers.common['Authorization'] = `Bearer ${token}`;
    
    fetchDashboardData();
  }, []);

  const fetchDashboardData = async () => {
    try {
      setLoading(true);
      
      // Получаем абонементы
      const subRes = await axios.get(`/subscription/client/${JSON.parse(localStorage.getItem('user')).id}`);
      if (subRes.data.length > 0) {
        setSubscription(subRes.data[0]);
      }

      // Получаем тренировки
      const workoutsRes = await axios.get(`/schedule/client/${JSON.parse(localStorage.getItem('user')).id}?status=scheduled`);
      setWorkouts(workoutsRes.data);

    } catch (error) {
      console.error('Error fetching dashboard data:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleLogout = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('user');
    window.location.href = '/';
  };

  if (loading) return <div className="loading">Загрузка...</div>;
  if (!user) return <div>Ошибка загрузки</div>;

  return (
    <div className="dashboard">
      <header className="dashboard-header">
        <h1>Добро пожаловать, {user.full_name}!</h1>
        <button onClick={handleLogout} className="logout-btn">Выйти</button>
      </header>

      <div className="dashboard-grid">
        {/* Карточка абонемента */}
        <div className="card subscription-card">
          <h3>Ваш абонемент</h3>
          {subscription ? (
            <>
              <div className="subscription-info">
                <h4>{subscription.subscription_type.name}</h4>
                <p>Действует до: {new Date(subscription.end_date).toLocaleDateString()}</p>
                <p>Осталось дней: {subscription.days_remaining}</p>
                <p>Посещений: {subscription.entries_count} / {subscription.entries_limit || '∞'}</p>
                <p>Статус: <span className={`status-${subscription.status}`}>{subscription.status}</span></p>
              </div>
              <div className="card-actions">
                <button onClick={() => window.location.href = '/subscription'}>Продлить</button>
                <button onClick={() => window.location.href = '/subscription'}>Детали</button>
              </div>
            </>
          ) : (
            <>
              <p>У вас нет активного абонемента</p>
              <button onClick={() => window.location.href = '/subscription'} className="primary-btn">
                Купить абонемент
              </button>
            </>
          )}
        </div>

        {/* Ближайшие тренировки */}
        <div className="card workouts-card">
          <h3>Ближайшие тренировки</h3>
          {workouts.length > 0 ? (
            <div className="workouts-list">
              {workouts.map(workout => (
                <div key={workout.id} className="workout-item">
                  <div className="workout-info">
                    <strong>{workout.workout_type}</strong>
                    <p>{new Date(workout.start_time).toLocaleString()}</p>
                    <p>Тренер: {workout.employee_name}</p>
                  </div>
                  <button 
                    className="cancel-btn"
                    onClick={async () => {
                      if (window.confirm('Отменить запись на тренировку?')) {
                        try {
                          await axios.post(`/schedule/${workout.id}/cancel?client_id=${user.id}`);
                          fetchDashboardData();
                        } catch (error) {
                          alert('Ошибка при отмене записи');
                        }
                      }
                    }}
                  >
                    Отменить
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <p>У вас нет запланированных тренировок</p>
          )}
          <button 
            onClick={() => window.location.href = '/booking'} 
            className="primary-btn"
          >
            Записаться на тренировку
          </button>
        </div>

        {/* Быстрые действия */}
        <div className="card quick-actions">
          <h3>Быстрые действия</h3>
          <button onClick={() => window.location.href = '/profile'}>
            Редактировать профиль
          </button>
          <button onClick={() => window.location.href = '/services'}>
            Услуги клуба
          </button>
          <button onClick={() => window.location.href = '/payments'}>
            История платежей
          </button>
          <button onClick={() => window.location.href = '/visits'}>
            История посещений
          </button>
        </div>

        {/* Информация о клубе */}
        <div className="card club-info">
          <h3>Информация о клубе</h3>
          <p>🕗 Часы работы: 8:00 - 22:00</p>
          <p>📞 Телефон: +7 (XXX) XXX-XX-XX</p>
          <p>📍 Адрес: ул. Примерная, д. 123</p>
          <button onClick={() => window.location.href = '/schedule'}>
            Расписание групповых занятий
          </button>
        </div>
      </div>
    </div>
  );
};

// Главный компонент приложения
const App = () => {
  return (
    <Router>
      <div className="app">
        <nav className="navbar">
          <div className="nav-brand">
            <Link to="/">🏋️ Фитнес-клуб "Энергия"</Link>
          </div>
          <div className="nav-links">
            <Link to="/">Главная</Link>
            <Link to="/login">Вход</Link>
            <Link to="/register">Регистрация</Link>
          </div>
        </nav>

        <main className="main-content">
          <Routes>
            <Route path="/" element={<Navigate to="/dashboard" />} />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
        </main>

        <footer className="footer">
          <p>© 2024 Фитнес-клуб "Энергия". Все права защищены.</p>
        </footer>
      </div>
    </Router>
  );
};

export default App;
