import type {Card, InitiativeStatus} from './forkProtocol'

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

export const initiativeReopenStatuses = new Set(['stale','reopen','offline','reconnecting'])
export const initiativeRecordedStatuses = new Set(['commented','accepted','rechecking','deferred','cancelled','rejected'])

export function initiativeReviewAvailable(status:InitiativeStatus|undefined) {
  return status?.mode==='auto'&&status.routes.length>0&&status.routes.every(route=>status.available.includes(route))
    &&!['stopped','profile','crashes','clock','authority_stopped','unavailable'].includes(status.reason)
}

export function initiativeReady(card:Card,generation?:number) {
  return !card.redacted&&!card.blockers.length&&card.checks.ok===true&&card.checks.independent===true
    &&card.proof?.ready===true&&card.proof.dissent?.length===0
    &&(card.checked_generation===undefined||generation===undefined||card.checked_generation===generation)
}
