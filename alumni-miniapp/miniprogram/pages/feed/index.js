// P4 信息流：单一时间序，筛选只有「全部 / 内推」，四态齐全（加载 / 空 / 错误 / 正常）。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

Page({
  data: {
    themeClass: theme.currentClass(),
    loading: true,
    loadingMore: false,
    error: '',
    filter: 'all',
    items: [],
    nextCursor: null,
    me: null
  },

  onShow() {
    this.setData({ themeClass: theme.currentClass() });
    this.bootstrap();
  },

  onPullDownRefresh() {
    this.bootstrap().then(() => wx.stopPullDownRefresh());
  },

  onReachBottom() {
    if (this.data.nextCursor && !this.data.loadingMore) {
      this.load(false);
    }
  },

  bootstrap() {
    return api
      .me()
      .then((me) => {
        this.setData({ me: me });
        if (me.status === 'unverified') {
          // P1：未认证用户不进入信息流
          wx.reLaunch({ url: '/pages/auth/index' });
          return null;
        }
        return this.load(true);
      })
      .catch((err) => {
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
          return;
        }
        this.setData({ loading: false, error: err.message });
      });
  },

  load(reset) {
    this.setData(reset ? { loading: true, error: '' } : { loadingMore: true });
    const cursor = reset ? null : this.data.nextCursor;
    return api
      .feed(this.data.filter, cursor)
      .then((data) => {
        const incoming = (data.items || []).map((item) => this.decorate(item));
        this.setData({
          loading: false,
          loadingMore: false,
          items: reset ? incoming : this.data.items.concat(incoming),
          nextCursor: data.next_cursor
        });
      })
      .catch((err) => {
        this.setData({ loading: false, loadingMore: false, error: err.message });
      });
  },

  decorate(item) {
    return {
      id: item.id,
      kind: item.kind,
      body: item.body,
      status: item.status,
      time: api.timeAgo(item.created_at),
      author: item.author,
      authorLabel: item.author.grad_year ? item.author.grad_year + ' 届 · ' + (item.author.dept || '院系未填') : '未认证',
      initial: (item.author.nickname || '校')[0],
      avatarUrl: api.mediaUrl(item.author.avatar),
      likes: item.likes,
      liked: item.liked,
      // 收藏与点赞独立：favorites 为收藏总数，favorited 为「我是否已收藏」
      favorites: item.favorites,
      favorited: item.favorited,
      comments: item.comments,
      mine: item.mine,
      job: item.job
    };
  },

  onFilter(event) {
    const filter = event.currentTarget.dataset.filter;
    if (filter === this.data.filter) {
      return;
    }
    this.setData({ filter: filter }, () => this.load(true));
  },

  onOpenItem(event) {
    const item = event.currentTarget.dataset.item;
    if (item.kind === 'job') {
      wx.navigateTo({ url: '/pages/job/index?id=' + item.id });
      return;
    }
    wx.navigateTo({ url: '/pages/detail/index?id=' + item.id });
  },

  onLike(event) {
    const item = event.currentTarget.dataset.item;
    api
      .toggleLike(item.id)
      .then((data) => {
        const items = this.data.items.map((one) => {
          if (one.id !== item.id) {
            return one;
          }
          return Object.assign({}, one, { liked: data.liked, likes: data.likes });
        });
        this.setData({ items: items });
      })
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }));
  },

  // 收藏 / 取消收藏：只更新本地列表里这一条，不重载整页，避免打断阅读位置
  onFavorite(event) {
    const item = event.currentTarget.dataset.item;
    api
      .toggleFavorite(item.id)
      .then((data) => {
        const items = this.data.items.map((one) => {
          if (one.id !== item.id) {
            return one;
          }
          return Object.assign({}, one, { favorited: data.favorited, favorites: data.favorites });
        });
        this.setData({ items: items });
        wx.showToast({ title: data.favorited ? '已收藏' : '已取消收藏', icon: 'none' });
      })
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }));
  },

  onReport(event) {
    const item = event.currentTarget.dataset.item;
    wx.navigateTo({
      url: '/pages/report/index?target_type=post&target_id=' + item.id + '&author_id=' + item.author.id
    });
  },

  goPost() {
    wx.switchTab({ url: '/pages/post/index' });
  },

  retry() {
    this.bootstrap();
  }
});
