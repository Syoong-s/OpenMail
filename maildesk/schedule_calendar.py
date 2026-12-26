"""Native, language-aware date grid shared by send-later and rescheduling."""
import calendar
import ctypes as C
from datetime import date

from .desktop_general import bind, P, I
from .i18n import date_label, language, text as _tr
from .ui_actions import icon_action


# ==========================================
# Function: Move between months without losing the requested day when it exists.
# Method: Clamp month and day at civil calendar bounds, including leap years.
# ==========================================
def add_months(day, offset):
    month = max(0, min(9999*12-1, (day.year-1)*12+day.month-1+offset))
    year, index = divmod(month, 12)
    last = calendar.monthrange(year+1, index+1)[1]
    return date(year+1, index+1, min(last, day.day))


# ==========================================
# Function: Resolve six rows of seven dates independently of the OS calendar locale.
# Method: Start on Monday in Chinese and Sunday in English, keeping adjacent days selectable.
# ==========================================
def month_cells(day, english):
    first = day.replace(day=1)
    start = first.toordinal()-(first.weekday()+int(english))%7
    return [date.fromordinal(n) if 1 <= n <= date.max.toordinal() else None
            for n in range(start, start+42)]


# ==========================================
# Function: Provide an accessible, keyboard-navigable date picker in the current app language.
# Method: Keep the 42 buttons for the lifetime of one form, with a single Tab stop inside the days.
# ==========================================
class ScheduleCalendar:
    # ==========================================
    # Function: Attach the date controls to an existing native scheduling editor.
    # Method: Share the form's callback group and use GTK layout and font metrics for every day.
    # ==========================================
    def __init__(self, form, day, select):
        self.form, self.select = form, select
        self.g = g = form.g
        self.focusable = bind(form.app,'gtk','gtk_widget_set_can_focus',None,P,I)
        self.english = language()=='en'
        self.buttons = []
        self.day = None
        self.widget = g.gtk_box_new(1,2)
        self.style(self.widget,'schedule-calendar')
        heading = g.gtk_box_new(0,4)
        self.caption = g.gtk_label_new(b'')
        g.gtk_label_set_xalign(self.caption,0)
        self.style(self.caption,'schedule-month')
        g.gtk_box_pack_start(heading,self.caption,1,1,0)
        g.gtk_box_pack_start(self.widget,heading,0,1,0)
        for delta, title, icon in ((-1,_tr('上个月'),'action-back'),(0,_tr('今天'),''),(1,_tr('下个月'),'action-next')):
            button = (icon_action(g,g.gtk_button_new(),title,icon,15) if icon
                      else g.gtk_button_new_with_label(title.encode()))
            g.gtk_box_pack_start(heading,button,0,0,0)
            g.connect(button,'clicked',lambda *unused,step=delta:self.move_month(step),group=form.group)
        names = ('Sun','Mon','Tue','Wed','Thu','Fri','Sat') if self.english else tuple('一二三四五六日')
        homogeneous = bind(form.app,'gtk','gtk_box_set_homogeneous',None,P,I)
        for week in range(7):
            row = g.gtk_box_new(0,2)
            homogeneous(row,1)
            g.gtk_box_pack_start(self.widget,row,0,1,0)
            for name in names:
                if week==0:
                    item = g.gtk_label_new(name.encode())
                    self.style(item,'schedule-weekday')
                else:
                    item = g.gtk_button_new()
                    self.style(item,'schedule-day')
                    index = len(self.buttons)
                    self.buttons.append(item)
                    g.connect(item,'clicked',lambda *unused,i=index:self.pick(self.cells[i]),group=form.group)
                g.gtk_box_pack_start(row,item,1,1,0)
        g.connect(self.widget,'key-press-event',self.key,count=3,returns=True,group=form.group)
        self.display(day)

    # ==========================================
    # Function: Toggle a native calendar style without replacing the control.
    # Method: Resolve current, adjacent and selected dates from the shared GTK stylesheet.
    # ==========================================
    def style(self,widget,role,enabled=True):
        g = self.g
        change = g.gtk_style_context_add_class if enabled else g.gtk_style_context_remove_class
        change(g.gtk_widget_get_style_context(widget),role.encode())

    # ==========================================
    # Function: Synchronize the grid after a preset or a manually edited valid date.
    # Method: Update day labels only on month changes and preserve entry focus during typing.
    # ==========================================
    def display(self,day):
        if self.day==day:
            return
        g = self.g
        change_month = not self.day or (self.day.month,self.day.year)!=(day.month,day.year)
        self.day = day
        if change_month:
            self.cells = month_cells(day,self.english)
            caption = (date_label(day).split(' ',1)[0]+f' {day.year}' if self.english
                       else f'{day.year}年 {day.month}月')
            g.label(self.caption,caption)
        for button,value in zip(self.buttons,self.cells):
            if change_month:
                g.gtk_button_set_label(button,str(value.day).encode() if value else b'')
                g.gtk_widget_set_sensitive(button,bool(value))
                g.gtk_widget_set_tooltip_text(button,date_label(value).encode() if value else None)
                self.style(button,'adjacent',not value or value.month!=day.month)
                self.style(button,'today',value==date.today())
            self.focusable(button,value==day)
            self.style(button,'active',value==day)

    # ==========================================
    # Function: Apply a pointer or keyboard selection to the local time field.
    # Method: Keep the selected date focused without committing or sending the draft.
    # ==========================================
    def pick(self,day):
        if day:
            self.display(day)
            self.select(day)
            self.g.gtk_widget_grab_focus(self.buttons[self.cells.index(day)])

    # ==========================================
    # Function: Handle the previous, today and next controls.
    # Method: Pass every navigation path through the same day selection routine.
    # ==========================================
    def move_month(self,delta):
        self.pick(add_months(self.day,delta) if delta else date.today())

    # ==========================================
    # Function: Support day and week navigation plus Page Up and Page Down.
    # Method: Translate standard GDK key values to bounded calendar increments.
    # ==========================================
    def key(self,widget,event,unused):
        key = C.c_uint()
        if not self.g.gdk_event_get_keyval(event,C.byref(key)):
            return False
        if key.value in (65365,65366):
            self.move_month(-1 if key.value==65365 else 1)
            return True
        step = {65361:-1,65363:1,65362:-7,65364:7}.get(key.value)
        if not step:
            return False
        self.pick(date.fromordinal(max(1,min(date.max.toordinal(),self.day.toordinal()+step))))
        return True
