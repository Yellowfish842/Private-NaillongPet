"""「奶龙的智能大脑」账号库流 mixin：多接口账号的列表管理（增删改/设为当前）。

设置页里嵌一块「接口账号库」：列出已保存的账号（名称 + 掩码 Key + 默认
标记），提供「添加 / 编辑 / 删除 / 设为当前」。新增/编辑复用独立的
AccountDialog（account_dialog.py），本 mixin 只做列表装配与状态同步，
保存后把库连同「当前在用连接」一起落盘。

经典版与最简版共用本 mixin：两版设置页各调一次 self._build_account_area()
把返回的控件插进自己的布局即可。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QListWidget, QListWidgetItem, QPushButton, QHBoxLayout, QVBoxLayout,
    QLabel, QMessageBox,
)

from .. import ai_config


class AccountsFlowMixin(object):
    # ================= 装配 =================
    def _build_account_area(self):
        """构建「接口账号库」区块（标题 + 列表 + 按钮行），返回外层控件。"""
        box = QListWidget()
        box.setMaximumHeight(140)
        box.setToolTip("已保存的接口账号；聊天时可在工具行按账号分组切模型")
        self._acc_list = box

        btn_add = QPushButton("添加")
        btn_add.setProperty("role", "ghost")
        btn_add.clicked.connect(self._account_add)
        btn_edit = QPushButton("编辑")
        btn_edit.setProperty("role", "ghost")
        btn_edit.clicked.connect(self._account_edit)
        btn_del = QPushButton("删除")
        btn_del.setProperty("role", "ghost")
        btn_del.clicked.connect(self._account_delete)
        btn_default = QPushButton("设为当前")
        btn_default.setProperty("role", "ghost")
        btn_default.setToolTip("把这个账号设为默认：新建对话与未单独选账号的"
                               "对话都用它连接")
        btn_default.clicked.connect(self._account_set_default)
        self._btn_account_default = btn_default

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(btn_add)
        row.addWidget(btn_edit)
        row.addWidget(btn_del)
        row.addWidget(btn_default)
        row.addStretch(1)

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(box)
        lay.addLayout(row)
        return lay

    # ================= 刷新 =================
    def _refresh_account_list(self):
        """按配置重填账号列表（保留当前选中项）。"""
        lst = getattr(self, "_acc_list", None)
        if lst is None:
            return
        cfg = ai_config.load_config()
        self._cfg = cfg
        active_id = str(cfg.get("active_account_id") or "").strip()
        accts = ai_config.get_accounts(cfg)
        selected = self._selected_account_id()
        lst.clear()
        for a in accts:
            mark = "（当前）" if a["id"] == active_id else ""
            label = "%s%s　·　%s" % (
                a["name"], mark, ai_config.mask_secret(a["api_key"]))
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, a["id"])
            it.setToolTip("%s\n地址：%s\n模型：%s" % (
                a["name"], a.get("api_base") or "-",
                ", ".join(ai_config.account_models(a)) or "-"))
            lst.addItem(it)
            if a["id"] == selected:
                lst.setCurrentItem(it)
        if lst.currentItem() is None and lst.count():
            lst.setCurrentRow(0)

    def _selected_account_id(self):
        lst = getattr(self, "_acc_list", None)
        if lst is None:
            return None
        it = lst.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    # ================= 增删改 =================
    def _account_add(self):
        from ..account_dialog import AccountDialog
        dlg = AccountDialog(self)
        if dlg.exec_() != AccountDialog.Accepted:
            return
        self._apply_account_edit(dlg.result_account, keep_active=True)

    def _account_edit(self):
        acc_id = self._selected_account_id()
        if not acc_id:
            QMessageBox.information(self, "没有选中", "先在列表里选一个账号。")
            return
        acct = ai_config.get_account(ai_config.load_config(), acc_id)
        if acct is None:
            return
        from ..account_dialog import AccountDialog
        dlg = AccountDialog(self, account=acct)
        if dlg.exec_() != AccountDialog.Accepted:
            return
        self._apply_account_edit(dlg.result_account, keep_active=False)

    def _apply_account_edit(self, account, keep_active):
        """把 AccountDialog 的结果写进库并落盘。

        keep_active=True（新增）：不动已有默认账号（除非库里原本没有默认）。
        keep_active=False（编辑）：编辑的是当前默认账号时，把顶层「当前在用
        连接」同步成新值，其余只改库条目。
        """
        if not account:
            return
        cfg = ai_config.load_config()
        was_active = (str(cfg.get("active_account_id") or "").strip()
                      == account.get("id"))
        saved = ai_config.upsert_account(cfg, account)
        if keep_active:
            aid = str(cfg.get("active_account_id") or "").strip()
            if not aid or ai_config.get_account(cfg, aid) is None:
                ai_config.set_active_account(cfg, saved["id"])
                was_active = True
        if was_active:
            ai_config.apply_account(cfg, saved)
        ai_config.save_config(cfg)
        self.config_changed = True
        self._refresh_account_list()
        if hasattr(self, "_load_values"):
            self._load_values()

    def _account_delete(self):
        acc_id = self._selected_account_id()
        if not acc_id:
            QMessageBox.information(self, "没有选中", "先在列表里选一个账号。")
            return
        acct = ai_config.get_account(ai_config.load_config(), acc_id) or {}
        ret = QMessageBox.question(
            self, "删除账号",
            "要删除账号「%s」吗？\n（其他对话若选了它，会自动回落默认账号）"
            % (acct.get("name") or "未命名"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        cfg = ai_config.load_config()
        was_active = (str(cfg.get("active_account_id") or "").strip()
                      == acc_id)
        ai_config.remove_account(cfg, acc_id)
        if was_active:
            # 当前连接改指向新的默认账号（库里没有则清空顶层连接）
            nxt = ai_config.active_account(cfg)
            if nxt is not None:
                ai_config.apply_account(cfg, nxt)
            else:
                cfg["api_key"] = ""
        ai_config.save_config(cfg)
        self.config_changed = True
        self._refresh_account_list()
        if hasattr(self, "_load_values"):
            self._load_values()

    def _account_set_default(self):
        acc_id = self._selected_account_id()
        if not acc_id:
            QMessageBox.information(self, "没有选中", "先在列表里选一个账号。")
            return
        cfg = ai_config.load_config()
        acct = ai_config.get_account(cfg, acc_id)
        if acct is None or not ai_config.set_active_account(cfg, acc_id):
            return
        ai_config.apply_account(cfg, acct)   # 当前在用连接切到该账号
        ai_config.save_config(cfg)
        self.config_changed = True
        self._refresh_account_list()
        if hasattr(self, "_load_values"):
            self._load_values()
