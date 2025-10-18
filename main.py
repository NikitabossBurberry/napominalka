import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, List
import pytz

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Хранение напоминаний (в реальном проекте лучше использовать БД)
reminders: Dict[str, Dict] = {}
user_reminders: Dict[int, List[str]] = {}

# Кнопки для выбора времени напоминания
TIME_BUTTONS = [
    [InlineKeyboardButton("За 30 минут", callback_data="30")],
    [InlineKeyboardButton("За 1 час", callback_data="60")],
    [InlineKeyboardButton("За 2 часа", callback_data="120")],
    [InlineKeyboardButton("За 6 часов", callback_data="360")],
    [InlineKeyboardButton("За 1 день", callback_data="1440")]
]

# Дни недели на русском
DAYS_RU = {
    'понедельник': 0,
    'вторник': 1,
    'среда': 2,
    'четверг': 3,
    'пятница': 4,
    'суббота': 5,
    'воскресенье': 6
}

def parse_reminder_text(text: str) -> tuple:
    """Парсит текст напоминания и возвращает день, время и описание"""
    parts = text.split()
    
    if len(parts) < 3:
        return None, None, None
    
    day_str = parts[0].lower()
    time_str = parts[1]
    description = ' '.join(parts[2:])
    
    # Проверяем день недели
    if day_str not in DAYS_RU:
        return None, None, None
    
    # Проверяем время
    try:
        time_obj = datetime.strptime(time_str, '%H:%M').time()
    except ValueError:
        return None, None, None
    
    return day_str, time_obj, description

def get_next_occurrence(day: str, time_obj: datetime.time) -> datetime:
    """Получает следующую дату события"""
    today = datetime.now().date()
    target_day = DAYS_RU[day]
    current_day = today.weekday()
    
    days_ahead = target_day - current_day
    if days_ahead < 0 or (days_ahead == 0 and time_obj <= datetime.now().time()):
        days_ahead += 7
    
    next_date = today + timedelta(days=days_ahead)
    return datetime.combine(next_date, time_obj)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик команды /start"""
    await update.message.reply_text(
        "Привет! Я бот для напоминаний.\n\n"
        "Команды:\n"
        "/new [день] [время] [описание] - создать напоминание\n"
        "/old [день] [время] [описание] - удалить напоминание\n"
        "/list - показать все напоминания\n\n"
        "Пример:\n"
        "/new четверг 13:00 занятие по русскому языку"
    )

async def new_reminder(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик команды /new"""
    if not context.args:
        await update.message.reply_text(
            "Использование: /new [день] [время] [описание]\n"
            "Пример: /new четверг 13:00 занятие по русскому языку"
        )
        return
    
    reminder_text = ' '.join(context.args)
    day, time_obj, description = parse_reminder_text(reminder_text)
    
    if not all([day, time_obj, description]):
        await update.message.reply_text(
            "Неверный формат. Используйте: /new [день] [время] [описание]\n"
            "Пример: /new четверг 13:00 занятие по русскому языку\n"
            "Доступные дни: понедельник, вторник, среда, четверг, пятница, суббота, воскресенье"
        )
        return
    
    # Сохраняем временные данные напоминания
    reminder_id = f"{update.effective_user.id}_{datetime.now().timestamp()}"
    context.user_data['pending_reminder'] = {
        'id': reminder_id,
        'day': day,
        'time': time_obj,
        'description': description,
        'next_occurrence': get_next_occurrence(day, time_obj)
    }
    
    # Показываем кнопки выбора времени напоминания
    keyboard = InlineKeyboardMarkup(TIME_BUTTONS)
    await update.message.reply_text(
        f"Напоминание создано: {description}\n"
        f"Когда: {day} в {time_obj.strftime('%H:%M')}\n\n"
        "За сколько до события прислать напоминание?",
        reply_markup=keyboard
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик нажатий на кнопки"""
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    minutes_before = int(query.data)
    
    # Получаем временные данные напоминания
    pending_reminder = context.user_data.get('pending_reminder')
    if not pending_reminder:
        await query.edit_message_text("Ошибка: данные напоминания не найдены")
        return
    
    # Сохраняем напоминание
    reminder_id = pending_reminder['id']
    reminders[reminder_id] = {
        'user_id': user_id,
        'day': pending_reminder['day'],
        'time': pending_reminder['time'],
        'description': pending_reminder['description'],
        'minutes_before': minutes_before,
        'next_occurrence': pending_reminder['next_occurrence'],
        'message_id': query.message.message_id
    }
    
    # Добавляем в список напоминаний пользователя
    if user_id not in user_reminders:
        user_reminders[user_id] = []
    user_reminders[user_id].append(reminder_id)
    
    # Запускаем задачу для напоминания
    asyncio.create_task(schedule_reminder(reminder_id, context))
    
    await query.edit_message_text(
        f"✅ Напоминание установлено!\n"
        f"Событие: {pending_reminder['description']}\n"
        f"Когда: {pending_reminder['day']} в {pending_reminder['time'].strftime('%H:%M')}\n"
        f"Напомню за: {minutes_before} минут"
    )
    
    # Очищаем временные данные
    del context.user_data['pending_reminder']

async def old_reminder(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик команды /old"""
    if not context.args:
        await update.message.reply_text(
            "Использование: /old [день] [время] [описание]\n"
            "Пример: /old четверг 13:00 занятие по русскому языку"
        )
        return
    
    reminder_text = ' '.join(context.args)
    day, time_obj, description = parse_reminder_text(reminder_text)
    
    if not all([day, time_obj, description]):
        await update.message.reply_text(
            "Неверный формат. Используйте: /old [день] [время] [описание]\n"
            "Пример: /old четверг 13:00 занятие по русскому языку"
        )
        return
    
    user_id = update.effective_user.id
    
    # Ищем и удаляем напоминание
    removed = False
    if user_id in user_reminders:
        for reminder_id in user_reminders[user_id][:]:
            reminder = reminders.get(reminder_id)
            if (reminder and 
                reminder['day'] == day and 
                reminder['time'] == time_obj and 
                reminder['description'] == description):
                
                # Удаляем напоминание
                del reminders[reminder_id]
                user_reminders[user_id].remove(reminder_id)
                removed = True
                break
    
    if removed:
        await update.message.reply_text("✅ Напоминание удалено!")
    else:
        await update.message.reply_text("❌ Напоминание не найдено")

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик команды /list"""
    user_id = update.effective_user.id
    
    if user_id not in user_reminders or not user_reminders[user_id]:
        await update.message.reply_text("У вас нет активных напоминаний")
        return
    
    message = "📋 Ваши напоминания:\n\n"
    for reminder_id in user_reminders[user_id]:
        reminder = reminders.get(reminder_id)
        if reminder:
            message += (
                f"• {reminder['description']}\n"
                f"  Когда: {reminder['day']} в {reminder['time'].strftime('%H:%M')}\n"
                f"  Напоминание за: {reminder['minutes_before']} минут\n\n"
            )
    
    await update.message.reply_text(message)

async def schedule_reminder(reminder_id: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Планирует отправку напоминания"""
    reminder = reminders.get(reminder_id)
    if not reminder:
        return
    
    try:
        # Вычисляем время напоминания
        reminder_time = reminder['next_occurrence'] - timedelta(minutes=reminder['minutes_before'])
        now = datetime.now()
        
        # Если время напоминания уже прошло, планируем на следующую неделю
        if reminder_time < now:
            reminder_time += timedelta(days=7)
            reminder['next_occurrence'] += timedelta(days=7)
        
        # Ждем до времени напоминания
        wait_seconds = (reminder_time - now).total_seconds()
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
        
        # Проверяем, что напоминание еще существует
        if reminder_id not in reminders:
            return
        
        # Отправляем напоминание
        await context.bot.send_message(
            chat_id=reminder['user_id'],
            text=f"🔔 Напоминание!\n\n{reminder['description']}\nЧерез {reminder['minutes_before']} минут!"
        )
        
        # Планируем следующее напоминание (на следующую неделю)
        reminder['next_occurrence'] += timedelta(days=7)
        asyncio.create_task(schedule_reminder(reminder_id, context))
        
    except Exception as e:
        logger.error(f"Ошибка в schedule_reminder: {e}")

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик ошибок"""
    logger.error(f"Exception while handling an update: {context.error}")

def main() -> None:
    """Запуск бота"""
    # Замените 'YOUR_BOT_TOKEN' на токен вашего бота
    application = Application.builder().token('8373988577:AAEyYYYrSR5hNE1hZPdMRfXHL3k6t6jkcDE').build()
    
    # Добавляем обработчики
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("new", new_reminder))
    application.add_handler(CommandHandler("old", old_reminder))
    application.add_handler(CommandHandler("list", list_reminders))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_error_handler(error_handler)
    
    # Запускаем бота
    print("Бот запущен...")
    application.run_polling()

if __name__ == '__main__':
    main()