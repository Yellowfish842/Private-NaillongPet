from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QListWidget, QListWidgetItem, QPushButton, QHBoxLayout, QVBoxLayout,
    QMessageBox,
)

from .. import ai_config


class AccountsFlowMixin:

    def _build_account_area(self):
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

    def _refresh_account_list(self):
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
        ai_config.apply_account(cfg, acct)
        ai_config.save_config(cfg)
        self.config_changed = True
        self._refresh_account_list()
        if hasattr(self, "_load_values"):
            self._load_values()
