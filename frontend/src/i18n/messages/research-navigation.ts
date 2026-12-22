export const researchNavigationMessages = {
  'zh-CN': {
    create: '新建对话', inProject: '在此项目中新建对话', all: '全部对话', locate: '定位当前',
    recent: '最近对话', noRecent: '打开对话后，会在这里显示。', archived: '已归档项目',
    includeArchived: '包含已归档', independent: '独立对话', scope: '对话范围', inProjects: '指定项目',
    manage: '管理项目', move: '移入项目', change: '更改所属项目', promoted: '由 Codex 建题',
    search: '搜索项目和对话', placeholder: '搜索项目、标题、研究问题或消息',
    noConversations: '暂无对话。', noMatches: '没有匹配的对话。', retry: '重试', changed: '归属或建题状态已更新。请关闭后重新选择对话。',
    busy: '正在处理 AI 请求，请等请求结束后再试。',
    outside: '当前对话不在此页', status: '对话状态', views: {all:'全部状态',attention:'待处理',running:'推进中',completed:'已完成'},
    finished: '本研究已结束。继续研究会新建对话，并关联原结论。', continue: '继续研究',
    archivedHint: '项目已归档，请先恢复项目。', refresh: '刷新', storageError: '浏览器无法保存最近对话，仍可使用全部对话。'
  },
  'en-US': {
    create: 'New conversation', inProject: 'New conversation in this project', all: 'All conversations', locate: 'Locate current',
    recent: 'Recent conversations', noRecent: 'Conversations you open will appear here.', archived: 'Archived projects',
    includeArchived: 'Include archived', independent: 'Independent', scope: 'Conversation scope', inProjects: 'Specific project',
    manage: 'Manage project', move: 'Move to project', change: 'Change project', promoted: 'Topic created by Codex',
    search: 'Search projects and conversations', placeholder: 'Search projects, titles, questions or messages',
    noConversations: 'No conversations yet.', noMatches: 'No matching conversations.', retry: 'Retry', changed: 'The project or topic status has changed. Close and select the conversation again.',
    busy: 'Wait for pending AI requests to finish, then try again.',
    outside: 'Current conversation is on another page', status: 'Conversation status', views: {all:'All statuses',attention:'Needs attention',running:'In progress',completed:'Completed'},
    finished: 'This research has ended. Continue in a new conversation linked to its conclusions.', continue: 'Continue research',
    archivedHint: 'Restore the archived project first.', refresh: 'Refresh', storageError: 'This browser cannot save recent conversations. All conversations is still available.'
  }
} as const;
