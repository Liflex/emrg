const labels = {
  ru: {
    active: 'Личный режим включён',
    inactive: 'Личный режим выключен для этого чата',
    uncertain: 'Личный режим не подтверждён',
    installation: 'Установка',
    project: 'Проект',
    limits: 'Только инструменты «Личности». Ваш текст сохраняется, личный ответ — только в открытом чате.',
    check: 'Режим проверяется при обработке сообщения.',
    queue: 'Для сообщений в очереди режим проверяется заново.',
    settings: 'Личность',
    openSettings: 'Открыть настройки личности',
  },
  en: {
    active: 'Personal mode is on',
    inactive: 'Personal mode is off for this chat',
    uncertain: 'Personal mode unconfirmed',
    installation: 'Installation',
    project: 'Project',
    limits: 'Persona tools only. Your message is saved. The personal reply stays in the open chat.',
    check: 'The mode is checked when the message is processed.',
    queue: 'The mode is checked again for queued messages.',
    settings: 'Persona',
    openSettings: 'Open persona settings',
  },
  zh: {
    active: '个性模式已开启',
    inactive: '此聊天的个性模式已关闭',
    uncertain: '个性模式尚未确认',
    installation: '安装实例',
    project: '项目',
    limits: '仅可使用个性中心工具。你的消息会被保存，个性回复仅在当前打开的聊天中显示。',
    check: '处理消息时会检查模式。',
    queue: '处理排队消息时会重新检查模式。',
    settings: '个性',
    openSettings: '打开个性设置',
  },
}

export function personaModeLabels(lang: string) {
  return labels[lang === 'en' || lang === 'zh' ? lang : 'ru']
}
