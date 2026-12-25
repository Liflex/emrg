export const states: Record<string,string> = {
  outdated:'Устарело',rechecking:'Повторная проверка',needs_model:'Для доработки выберите фоновую модель.',
  rolled_back:'Выполнен откат',review:'На проверке',deferred:'Отложено',editing:'Доработка',checking:'Проверяем условие',
  waiting:'Ожидание завершения задач',committed:'Перезапуск',applied:'Применено',
  rejected:'Отклонено',cancelled:'Отменено',stale:'Редакция изменилась. Откройте её заново.',
  rollback_required:'Нужен откат',blocked:'Заблокировано',commented:'Сохранено',accepted:'Принято',
  unchecked:'Повторите проверки',busy:'Дождитесь завершения переключения'
}
export const actions:Record<string,string>={
  accept:'Принять',condition:'Принять с условием',revise:'На доработку',comment:'Комментировать',
  defer:'Отложить',reject:'Отклонить',cancel:'Отменить'
}
