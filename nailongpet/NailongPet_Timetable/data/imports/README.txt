把这个文件夹当成"课表收集箱"：

1. 从教务系统 / 日历导出的 .ics 文件，直接丢进来；
2. 自己整理的 .json 文件（格式见 ../samples/timetable.example.json）也可以丢进来；
3. **PDF / Word / Excel 课表**（.pdf / .docx / .xlsx / .csv / .txt）也丢进来，
   然后在面板里点「导入 → 用 AI 识别课表…」——让人工智能帮你认；
4. 打开课表面板，点「导入」——菜单里会自动列出这里的 ICS / JSON 文件；
5. 也可以用环境变量指定文件：
   NAILONGPET_TIMETABLE_ICS=D:\我的课表.ics
   NAILONGPET_TIMETABLE_JSON=D:\我的课表.json

注意：
- ICS / JSON 导入是"整套替换"，不是合并；替换前会自动备份到 ../backup/。
- AI 识别会把文件里的**文字**发给你配置的模型服务商（不发明文件本身）；
  认完先在预览里核对，再点「应用到课表」。
