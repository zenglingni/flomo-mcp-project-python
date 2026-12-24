// 我的收藏：展示本人收藏的全部内容（帖子 / 动态 / 内推岗位），点击回到对应详情页。
// 数据来源 GET /api/favorites，条目字段与信息流一致，因此跳转规则也与信息流保持一致：
// kind=job 走岗位详情（唯一私信入口所在），其余走帖子详情。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

Page({
  data: {
    themeClass: theme.currentClass(),
    loading: true,
    error: '',
    items: []
  },

  onShow() {
    // 从详情页返回时可能刚取消过收藏，每次进入都重新拉取，保证列表与本页同步
    this.setData({ themeClass: theme.currentClass() });
    this.load();
  },

  load() {
    this.setData({ loading: true, error: '' });
    api
      .favorites()
      .then((data) => {
        this.setData({ loading: false, items: (data.items || []).map((item) => this.decorate(item)) });
      })
      .catch((err) => {
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
          return;
        }
        this.setData({ loading: false, error: err.message });
      });
  },

  // 把接口字段整理成页面直接可用的展示字段（时间、身份标签、头像地址、类型标签）
  decorate(item) {
    return {
      id: item.id,
      kind: item.kind,
      kindLabel: item.kind === 'job' ? '内推岗位' : '动态',
      body: item.body,
      jobTitle: item.job ? item.job.title : '',
      nickname: item.author.nickname,
      authorLabel: item.author.grad_year
        ? item.author.grad_year + ' 届 · ' + (item.author.dept || '院系未填')
        : '未认证',
      initial: (item.author.nickname || '校')[0],
      avatarUrl: api.mediaUrl(item.author.avatar),
      // favorited_at 是收藏时间，与内容发布时间分开显示，便于回忆「什么时候收的」
      favoritedTime: api.timeAgo(item.favorited_at)
    };
  },

  // 跳转对应详情：岗位 → 岗位页；帖子 / 动态 → 帖子详情
  onOpen(event) {
    const item = event.currentTarget.dataset.item;
    if (item.kind === 'job') {
      wx.navigateTo({ url: '/pages/job/index?id=' + item.id });
      return;
    }
    wx.navigateTo({ url: '/pages/detail/index?id=' + item.id });
  },

  goFeed() {
    wx.switchTab({ url: '/pages/feed/index' });
  },

  retry() {
    this.load();
  }
});
