"""Local send-later date presets, validation and native calendar selection."""
from .i18n import text as _tr
from datetime import datetime,timedelta
import time

PRESETS=[('today',_tr('今天稍后')),('tonight',_tr('今晚')),('tomorrow',_tr('明天上午')),('tomorrow_evening',_tr('明晚')),
         ('weekend',_tr('周末')),('next_week',_tr('下周')),('month',_tr('一个月后'))]

# ==========================================
# Function: Resolve a local schedule preset using user-selected morning/evening times.
# Method: Preserve wall-clock meaning and move expired same-day presets to the next valid date.
# ==========================================
def preset_time(key, store, now=None):
    now=now or datetime.now();morning=store.preference('schedule_morning','09:00');evening=store.preference('schedule_evening','20:00')
    # ==========================================
    # Function: Combine a preset day and validated local clock preference.
    # Method: Keep date arithmetic independent of the timezone conversion at queue time.
    # ==========================================
    def at(date,value):return datetime.combine(date,datetime.strptime(value,'%H:%M').time())
    if key=='today':return (now+timedelta(hours=store.preference('schedule_today_hours',2))).replace(second=0,microsecond=0)
    if key=='tonight':result=at(now.date(),evening)
    elif key=='tomorrow':result=at(now.date()+timedelta(days=1),morning)
    elif key=='tomorrow_evening':result=at(now.date()+timedelta(days=1),evening)
    elif key=='weekend':result=at(now.date()+timedelta(days=(5-now.weekday())%7),morning)
    elif key=='next_week':result=at(now.date()+timedelta(days=7-now.weekday()),morning)
    elif key=='month':result=at(now.date()+timedelta(days=30),morning)
    else:raise ValueError(_tr('未知时间预设'))
    if result<=now:result+=timedelta(days=7 if key=='weekend' else 1)
    return result

# ==========================================
# Function: Validate a future local/offset-aware time before queueing delivery.
# Method: Reject past, excessively distant and nonexistent local DST wall-clock values.
# ==========================================
def schedule_timestamp(value, now=None):
    now=time.time() if now is None else now
    try:
        selected=datetime.fromisoformat(value.strip()) if isinstance(value,str) else value
        stamp=selected.timestamp()
    except (ValueError,OverflowError,OSError) as error:
        raise ValueError(_tr('请填写有效的日期和时间，格式为 YYYY-MM-DD HH:MM。')) from error
    if selected.tzinfo is None and datetime.fromtimestamp(stamp).replace(microsecond=0)!=selected.replace(microsecond=0):
        raise ValueError(_tr('这个本地时间不存在，请重新选择'))
    if stamp<=now:raise ValueError(_tr('请选择未来的发送时间'))
    if stamp>now+366*86400:raise ValueError(_tr('发送时间最多提前一年'))
    return stamp

# ==========================================
# Function: Select a schedule with quick presets, a native calendar and editable local time.
# Method: Return only after explicit confirmation, keeping invalid choices open for correction.
# ==========================================
def choose_schedule(app, title=_tr('稍后发送'), current='', clear=True):
    from .desktop_forms import Form
    g=app.g;enabled=app.service.store.preference('schedule_enabled',[key for key,_ in PRESETS])
    options=[(key,label) for key,label in PRESETS if key in enabled]+[('custom',_tr('自定日期和时间'))]
    from .schedule_calendar import ScheduleCalendar
    initial=preset_time('tomorrow',app.service.store)
    invalid=False
    if current:
        try:initial=datetime.fromisoformat(current)
        except ValueError:invalid=True
    form=Form(app,title,[('preset',_tr('快捷时间'),'combo',options),('when',_tr('日期和时间'),'text',[])],580)
    updating=False

    # ==========================================
    # Function: Keep presets, typed local time and the calendar on one date.
    # Method: Guard programmatic updates and allow incomplete text until confirmation.
    # ==========================================
    def set_time(value):
        nonlocal updating
        updating=True
        try:
            form.value('when',value.isoformat(sep=' ',timespec='minutes'))
            form.calendar.display(value.date())
        finally:updating=False

    # ==========================================
    # Function: Apply the selected quick time to the date and clock controls.
    # Method: Keep a manually chosen time untouched when switching to Custom.
    # ==========================================
    def selected(*unused):
        key=form.value('preset')
        if key and key!='custom':set_time(preset_time(key,app.service.store))

    # ==========================================
    # Function: Combine the chosen date with the editor's local clock.
    # Method: Preserve the entered hour and minute, including after a quick preset.
    # ==========================================
    def day_selected(day):
        try:clock=datetime.fromisoformat(form.value('when')).timetz()
        except ValueError:clock=datetime.strptime(app.service.store.preference('schedule_morning','09:00'),'%H:%M').time()
        form.value('preset','custom')
        set_time(datetime.combine(day,clock))

    # ==========================================
    # Function: Mirror valid manual edits while leaving partial input available for correction.
    # Method: Change only the preset and grid without rewriting the user's entry on every keystroke.
    # ==========================================
    def typed(*unused):
        if updating:return
        form.value('preset','custom')
        try:value=datetime.fromisoformat(form.value('when'))
        except ValueError:return
        form.calendar.display(value.date())

    form.calendar=ScheduleCalendar(form,initial.date(),day_selected)
    g.gtk_box_pack_start(form.content,form.calendar.widget,0,1,0)
    if invalid:form.value('when',current)
    else:set_time(initial)
    g.connect(form.fields['preset'][0],'changed',selected,group=form.group)
    g.connect(form.fields['when'][0],'changed',typed,group=form.group)
    form.value('preset','custom' if current or 'tomorrow' not in enabled else 'tomorrow')
    form.button(_tr('取消'),-6)
    if clear:form.button(_tr('清除计划'),2)
    form.button(_tr('确认时间'),1)
    g.label(form.note,_tr('使用此系统本地时间。客户端运行时投递；关闭后保留计划，下次启动处理已到期邮件。'))
    g.gtk_widget_show_all(form.window)
    try:
        while True:
            response=g.gtk_dialog_run(form.window)
            if response==2:return ''
            if response!=1:return None
            try:
                stamp=schedule_timestamp(form.value('when'))
                return datetime.fromtimestamp(stamp).isoformat(timespec='minutes')
            except ValueError as error:g.label(form.note,str(error))
    finally:form.close()
