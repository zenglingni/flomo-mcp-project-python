// 帖子详情：正文、点赞、评论列表与评论输入。岗位类内容转发到 P6 岗位页。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

Page({
  data: {
    themeClass: theme.currentClass(),
    id: 0,
    loading: true,
    error: '',
    post: null,
    draft: '',
    sending: false,
    formError: ''
  },

  onLoad(options) {
    this.setData({ id: Number(options.id || 0), themeClass: theme.currentClass() });
    this.load();
  },

  load() {
    if (!this.data.id) {
      this.setData({ loading: false, error: '内容不存在，请返回列表' });
      return;
    }
    this.setData({ loading: true, error: '' });
    api
      .postDetail(this.data.id)
      .then((post) => {
        if (post.kind === 'job') {
          wx.redirectTo({ url: '/pages/job/index?id=' + post.id });
          return;
        }
        this.setData({ loading: false, post: this.decorate(post) });
      })
      .catch((err) => {
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
          return;
        }
        this.setData({ loading: false, error: err.message });
      });
  },

  decorate(post) {
    return Object.assign({}, post, {
      time: api.timeAgo(post.created_at),
      authorLabel: post.author.grad_year
        ? post.author.grad_year + ' 届 · ' + (post.author.dept || '院系未填')
        : '未认证',
      initial: (post.author.nickname || '校')[0],
      avatarUrl: api.mediaUrl(post.author.avatar),
      comment_list: (post.comment_list || []).map((one) =>
        Object.assign({}, one, { time: api.timeAgo(one.created_at), initial: (one.nickname || '校')[0] })
      )
    });
  },

  onDraftInput(event) {
    this.setData({ draft: event.detail.value, formError: '' });
  },

  onLike() {
    api
      .toggleLike(this.data.id)
      .then((data) => {
        this.setData({ 'post.liked': data.liked, 'post.likes': data.likes });
      })
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }));
  },

  // 收藏 / 取消收藏：只刷新收藏相关两个字段，点赞与评论状态不受影响
  onFavorite() {
    api
      .toggleFavorite(this.data.id)
      .then((data) => {
        this.setData({ 'post.favorited': data.favorited, 'post.favorites': data.favorites });
        wx.showToast({ title: data.favorited ? '已收藏' : '已取消收藏', icon: 'none' });
      })
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }));
  },

  onComment() {
    const body = (this.data.draft || '').trim();
    if (!body) {
      this.setData({ formError: '请先写评论内容' });
      return;
    }
    this.setData({ sending: true, formError: '' });
    api
      .addComment(this.data.id, body)
      .then((data) => {
        this.setData({ sending: false, draft: '' });
        if (data.status === 'pending') {
          wx.showToast({ title: '评论待审核后可见', icon: 'none' });
        }
        this.load();
      })
      .catch((err) => {
        // 机审拦截同样保留草稿
        this.setData({ sending: false, formError: err.message });
      });
  },

  onReport() {
    const post = this.data.post;
    wx.navigateTo({
      url: '/pages/report/index?target_type=post&target_id=' + post.id + '&author_id=' + post.author.id
    });
  }
});
