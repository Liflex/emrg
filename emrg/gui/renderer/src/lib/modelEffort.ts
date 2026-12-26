const labels = new Map([
  ['default','По умолчанию'], ['none','Без рассуждений'], ['max','Максимальный'], ['minimal','Минимальный'],
  ['low','Низкий'], ['medium','Средний'], ['high','Высокий'], ['xhigh','Очень высокий'],
])

export function effortLabel(value:string) {
  return labels.get(value) ?? value
}
