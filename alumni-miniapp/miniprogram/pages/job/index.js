// P6 岗位详情与一次性私信：唯一的私信入口，只在该岗位上下文内、只可发起一次。
const api = require('../../utils/api');
const theme = require('../../utils/theme');

Page({
  data: {
    themeClass: theme.currentClass(),
    id: 0,
    loading: true,
    error: '',
    me: null,
    post: null,
    mode: 'detail',
    draft: '',
    formError: '',
    sending: false,
    thread: null,
    applyDisabledReason: ''
  },

  onLoad(options) {
    this.setData({ id: Number(options.id || 0), themeClass: theme.currentClass() });
    this.load();
  },

  load() {
    this.setData({ loading: true, error: '' });
    Promise.all([api.me(), api.postDetail(this.data.id)])
      .then((result) => {
        const me = result[0];
        const post = result[1];
        if (post.kind !== 'job') {
          wx.redirectTo({ url: '/pages/detail/index?id=' + post.id });
          return;
        }
        const postView = Object.assign({}, post, {
          time: api.timeAgo(post.created_at),
          authorLabel: post.author.grad_year
            ? post.author.grad_year + ' 届 · ' + (post.author.dept || '院系未填')
            : '未认证'
        });
        this.setData({
          loading: false,
          me: me,
          post: postView,
          applyDisabledReason: this.reasonFor(me, postView)
        });
        if (postView.my_dm_thread_id) {
          this.loadThread(postView.my_dm_thread_id);
        }
      })
      .catch((err) => {
        if (err.code === 'unauthenticated') {
          wx.reLaunch({ url: '/pages/auth/index' });
          return;
        }
        this.setData({ loading: false, error: err.message });
      });
  },

  reasonFor(me, post) {
    if (post.mine) {
      return '这是你自己发布的岗位';
    }
    if (!me || me.status !== 'verified') {
      return '认证通过后才能申请内推';
    }
    if (post.my_dm_thread_id) {
      return '该岗位已发起过申请';
    }
    return '';
  },

  loadThread(threadId) {
    api
      .getThread(threadId)
      .then((thread) => {
        const messages = (thread.messages || []).map((one) =>
          Object.assign({}, one, {
            time: api.timeAgo(one.created_at),
            mine: one.sender_id === (this.data.me ? this.data.me.id : 0)
          })
        );
        this.setData({ mode: 'chat', thread: Object.assign({}, thread, { messages: messages }) });
      })
      .catch((err) => {
        if (err.code === 'dm_forbidden' || err.code === 'not_found') {
          this.setData({ mode: 'detail', applyDisabledReason: err.message });
          return;
        }
        this.setData({ error: err.message, loading: false });
      });
  },

  onApplyStart() {
    this.setData({ mode: 'apply', draft: '', formError: '' });
  },

  onDraftInput(event) {
    this.setData({ draft: event.detail.value, formError: '' });
  },

  onSendApply() {
    const body = (this.data.draft || '').trim();
    if (!body) {
      this.setData({ formError: '请先写一句打招呼的话，说明你的届别与想了解的岗位信息' });
      return;
    }
    if (body.length > 200) {
      this.setData({ formError: '私信最多 200 字，当前 ' + body.length + ' 字' });
      return;
    }
    this.setData({ sending: true, formError: '' });
    api
      .startDm(this.data.id, body)
      .then((data) => {
        this.setData({ sending: false, draft: '' });
        this.loadThread(data.thread_id);
      })
      .catch((err) => {
        this.setData({ sending: false });
        if (err.code === 'dm_already_sent') {
          this.setData({ mode: 'detail' });
          this.load();
          return;
        }
        this.setData({ formError: err.message });
      });
  },

  onSendReply() {
    const body = (this.data.draft || '').trim();
    if (!body) {
      this.setData({ formError: '请先写回复内容' });
      return;
    }
    this.setData({ sending: true, formError: '' });
    api
      .replyDm(this.data.thread.id, body)
      .then(() => {
        this.setData({ sending: false, draft: '' });
        this.loadThread(this.data.thread.id);
      })
      .catch((err) => this.setData({ sending: false, formError: err.message }));
  },

  onReport() {
    const post = this.data.post;
    wx.navigateTo({
      url: '/pages/report/index?target_type=post&target_id=' + post.id + '&author_id=' + post.author.id
    });
  },

  // 收藏 / 取消收藏岗位：岗位也属于内容，收藏后可在「我的 → 我的收藏」回看
  onFavorite() {
    const post = this.data.post;
    api
      .toggleFavorite(post.id)
      .then((data) => {
        this.setData({ 'post.favorited': data.favorited, 'post.favorites': data.favorites });
        wx.showToast({ title: data.favorited ? '已收藏' : '已取消收藏', icon: 'none' });
      })
      .catch((err) => wx.showToast({ title: err.message, icon: 'none' }));
  }
});
