"""Offline checks for desktop colors, calendar navigation and transient controls."""
from datetime import date, timedelta
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from maildesk.activity_heatmap import calendar_geometry, calendar_months
from maildesk.activity_style import heat_colors
from maildesk.appearance_theme import PRESETS, ROLES, effective_palette, preferences, stylesheet
from maildesk.desktop_activity import MailActivity
from maildesk.desktop_forms import editor_form_xml
from maildesk.i18n import text as tr
from maildesk.message_style import BUBBLE_DEFAULTS, BUBBLE_KEYS
from maildesk.native_surfaces import NativeSurfaces
from maildesk.schedule_calendar import add_months, month_cells
from maildesk.scheduling import schedule_timestamp
from maildesk.semantic_style import on_accent
from maildesk.symbolic_icons import symbolic
from maildesk.ui_typography import BASE_CSS, font_stylesheet
from maildesk.windows_frame import frame_colors

ASSETS = Path(__file__).resolve().parents[1] / 'maildesk' / 'desktop_assets'


# ==========================================
# Function: Measure the actual contrast of two rendered RGB colors.
# Method: Convert sRGB channels to linear luminance independently of the application helper.
# ==========================================
def contrast(first, second):
    values = []
    for token in (first, second):
        channels = (v / 255 for v in bytes.fromhex(token[1:]))
        linear = (c / 12.92 if c < .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels)
        values.append(.05 + sum(c * k for c, k in zip(linear, (.2126, .7152, .0722))))
    return max(values) / min(values)


# ==========================================
# Function: Check all palette providers, including the default pre-login theme.
# Method: Compare the named GTK tokens, interactive roles and actual rendered text contrast.
# ==========================================
class ThemeTests(unittest.TestCase):
    # ==========================================
    # Function: Prevent palette gaps and unreadable type when creating secondary windows.
    # Method: Render every shipped preset and compare its declarations to the base style and calendar.
    # ==========================================
    def test_presets_cover_the_same_named_colors(self):
        declarations = r'@define-color tm_(\w+) ([^;]+);'
        names = set(dict(re.findall(declarations, BASE_CSS)))
        for scheme in PRESETS:
            with self.subTest(scheme=scheme):
                settings = {'appearance_scheme': scheme}
                values = preferences(SimpleNamespace(preference=settings.get))
                source = font_stylesheet(stylesheet(values), 20)
                roles = dict(re.findall(declarations, source))
                self.assertEqual(set(roles), names)
                self.assertLessEqual(set(re.findall(r'@tm_(\w+)', BASE_CSS + source)), names)
                for name in ('text', 'dim', 'muted', 'accent', 'rose'):
                    self.assertGreaterEqual(contrast(roles[name], roles['surface']), 4.5, name)
                self.assertGreaterEqual(contrast(roles['accent'], roles['on_accent']), 4.5)
                frame = frame_colors(effective_palette(values))
                self.assertEqual(tuple('#'+color.to_bytes(3,'little').hex() for color in frame),
                                 (roles['border'],roles['chrome'],roles['text']))
                colors = heat_colors(effective_palette(values))
                self.assertEqual(len(set(colors)), 5)
                self.assertEqual(colors[-1], roles['accent'])
                for color in colors:
                    self.assertIn(color, source)

    # ==========================================
    # Function: Keep custom primary action text readable across the luminance transition.
    # Method: Sweep neutrals plus samples with dominant red, green and blue channels.
    # ==========================================
    def test_custom_action_colors(self):
        for intensity in range(256):
            for channels in ((intensity,)*3, (intensity,0,127), (40,intensity,255), (100,110,intensity)):
                accent = '#' + bytes(channels).hex()
                self.assertGreaterEqual(contrast(accent, on_accent(accent)), 4.5, accent)

    # ==========================================
    # Function: Keep system-theme settings, message defaults and staged previews aligned.
    # Method: Supply a light OS selection and preserve a user-defined bubble and custom palette.
    # ==========================================
    def test_system_theme_and_user_colors(self):
        settings = {'theme': 'system', BUBBLE_KEYS[0]: '#345678'}
        store = SimpleNamespace(preference=settings.get)
        light = preferences(store, 'light')
        dark = preferences(store, 'dark')
        self.assertEqual(tuple(light['color_'+role] for role in ROLES), PRESETS['paper'][1])
        self.assertEqual(tuple(dark['color_'+role] for role in ROLES), PRESETS['codex'][1])
        self.assertEqual(light[BUBBLE_KEYS[0]], '#345678')
        self.assertEqual(light[BUBBLE_KEYS[1]], BUBBLE_DEFAULTS['light'][1])
        settings[BUBBLE_KEYS[1]] = BUBBLE_DEFAULTS['dark'][1]
        self.assertEqual(preferences(store, 'light')[BUBBLE_KEYS[1]], BUBBLE_DEFAULTS['light'][1])
        settings.update(appearance_scheme='custom', color_accent='#326BFF')
        self.assertEqual(preferences(store, 'dark')['color_accent'], '#326bff')

    # ==========================================
    # Function: Keep restored settings usable after a profile with invalid theme names is imported.
    # Method: Pass unknown scheme values through the full saved-palette resolution path.
    # ==========================================
    def test_unknown_saved_scheme(self):
        for value in ('missing', None, [], 123):
            settings = {'theme':value, 'appearance_scheme':value}
            values = preferences(SimpleNamespace(preference=settings.get))
            self.assertEqual(values['appearance_scheme'], 'original')
            self.assertEqual(tuple(values['color_'+role] for role in ROLES), PRESETS['codex'][1])

    # ==========================================
    # Function: Restrict runtime tinting to monochrome controls.
    # Method: Check representative brand, status, file and arbitrary external image paths.
    # ==========================================
    def test_symbolic_artwork_scope(self):
        self.assertTrue(symbolic(ASSETS / 'icons' / 'settings-general.svg'))
        self.assertTrue(symbolic(ASSETS / 'icons' / 'activity-calendar.svg'))
        for relative in ('icon.svg','brand-on-dark.svg','icons/file-pdf.svg','icons/contact-starred.svg',
                         'icons/spark-layout-pin-active.svg','icons/inbox-preview-smart.svg','icons/photo.png'):
            self.assertFalse(symbolic(ASSETS / relative), relative)


# ==========================================
# Function: Cover the date picker and the smaller annual summary calendar.
# Method: Check both language grids, leap years, boundary years and extreme panel widths.
# ==========================================
class CalendarTests(unittest.TestCase):
    # ==========================================
    # Function: Make every visible month a continuous and selectable six-week grid.
    # Method: Verify the weekday offsets and clipping for both supported first days.
    # ==========================================
    def test_calendar_grid(self):
        for day in (date.min, date(2024,2,29), date(2025,6,1), date(2026,12,31), date.max):
            for english in (True, False):
                cells = month_cells(day, english)
                self.assertEqual(len(cells), 42)
                self.assertEqual(cells.count(day), 1)
                visible = [cell for cell in cells if cell]
                self.assertEqual(visible[-1]-visible[0], timedelta(days=len(visible)-1))
                for index, value in enumerate(cells):
                    if value:
                        self.assertEqual(index%7, (value.weekday()+english)%7)

    # ==========================================
    # Function: Guard leap-day selection and invalid scheduling input.
    # Method: Exercise month-end clamps, civil date boundaries and a recoverable validation failure.
    # ==========================================
    def test_cross_month(self):
        self.assertEqual(add_months(date(2028,1,31),1), date(2028,2,29))
        self.assertEqual(add_months(date(2028,2,29),12), date(2029,2,28))
        self.assertEqual(add_months(date(2026,1,1),-1), date(2025,12,1))
        self.assertEqual(add_months(date.min,-1), date.min)
        self.assertEqual(add_months(date.max,1), date.max)
        with self.assertRaisesRegex(ValueError,'YYYY-MM-DD HH:MM'):
            schedule_timestamp('2026-02-30 09:30')

    # ==========================================
    # Function: Detect month label collisions and truncated day cells.
    # Method: Compare calculated geometry across narrow readers and large screens throughout a leap year.
    # ==========================================
    def test_heatmap_layout(self):
        for width in (80,160,300,339,340,410,552,817,1200,2400):
            left, step, size = calendar_geometry(width)
            self.assertGreater(size,0)
            self.assertLess(size,step)
            self.assertLessEqual(left+52*step+size+1,width)
            for month in range(1,13):
                captions = list(calendar_months(date(2024,month,24),left,step,width))
                for (_, x), (_, y) in zip(captions,captions[1:]):
                    self.assertGreaterEqual(y-x,35)
                self.assertTrue(all(x>=0 and x+29<=width for _,x in captions))
                if width>=800:self.assertGreaterEqual(len(captions),11)


# ==========================================
# Function: Guard native timeline updates against full-row icon replacement and stale state.
# Method: Drive the real row reconciliation with independent handles and counted artwork changes.
# ==========================================
class TimelineTests(unittest.TestCase):
    # ==========================================
    # Function: Build a disposable timeline without a display server.
    # Method: Provide unique native handles and enough distinct messages to model a populated day.
    # ==========================================
    def setUp(self):
        self.activity = MailActivity.__new__(MailActivity)
        self.activity.g = self.g = Mock()
        self.activity.timeline = 1
        self.activity.rows = {}
        self.g.gtk_box_new.side_effect = iter(range(10,1000))
        self.g.gtk_button_new.side_effect = iter(range(1000,2000))
        self.items = [dict(id=str(i),sender='studio@example.invalid',sender_name='Studio',
                           recipients='demo@example.invalid',subject=str(i),preview='Notes',
                           direction='received',timestamp=1_750_000_000+i,seen=False,done=False)
                      for i in range(48)]

    # ==========================================
    # Function: Limit a single read or archive change to its own action and tooltip.
    # Method: Mutate an item in place and separately refresh hidden copy IDs without repainting.
    # ==========================================
    def test_only_changed_actions_redraw(self):
        with patch('maildesk.desktop_activity.state_action') as state, \
                patch('maildesk.desktop_activity.icon_action') as fixed:
            self.activity.render_rows(self.items)
            self.assertEqual(state.call_count,96)
            self.assertEqual(fixed.call_count,48)
            self.g.reset_mock()
            state.reset_mock()
            fixed.reset_mock()
            row = self.activity.rows['17']
            self.items[17]['seen'] = True
            self.activity.render_rows(self.items)
            state.assert_called_once_with(self.g,row['seen'],tr('标为未读'),'spark-layout-seen',True,14)
            self.g.gtk_style_context_remove_class.assert_called_once_with(
                self.g.gtk_widget_get_style_context.return_value,b'activity-unread')
            state.reset_mock()
            self.items[17] = dict(self.items[17],copy_ids=['17','copy'])
            self.activity.render_rows(self.items)
            self.assertEqual(row['item']['copy_ids'],['17','copy'])
            state.assert_not_called()
            self.items[17]['done'] = True
            self.activity.render_rows(self.items)
            state.assert_called_once_with(self.g,row['done'],tr('移回收件箱'),'spark-layout-done',True,14)
            state.reset_mock()
            self.items[17]['seen'] = False
            self.activity.render_rows(self.items)
            state.assert_called_once_with(self.g,row['seen'],tr('标为已读'),'spark-layout-seen',False,14)
            fixed.assert_not_called()
            self.g.gtk_box_reorder_child.assert_not_called()
            self.g.gtk_widget_show_all.assert_not_called()
            self.g.gtk_widget_destroy.assert_not_called()

    # ==========================================
    # Function: Keep displayed order, row identity and callback ownership correct when a day changes.
    # Method: Reorder four rows, remove one and replace another's preview at the same position.
    # ==========================================
    def test_reordering_and_replacement(self):
        with patch('maildesk.desktop_activity.state_action') as state, \
                patch('maildesk.desktop_activity.icon_action'):
            self.activity.render_rows(self.items[:4])
            original = dict(self.activity.rows)
            self.g.reset_mock()
            state.reset_mock()
            self.activity.render_rows([self.items[i] for i in (2,1,3,0)])
            self.assertEqual(list(self.activity.rows),['2','1','3','0'])
            self.assertEqual([c.args for c in self.g.gtk_box_reorder_child.call_args_list],
                             [(1,original[key]['root'],index) for index,key in enumerate(self.activity.rows)])
            state.assert_not_called()
            self.g.reset_mock()
            self.activity.render_rows([self.items[2],dict(self.items[3],preview='Updated'),self.items[0]])
            self.assertEqual(list(self.activity.rows),['2','3','0'])
            self.assertIs(self.activity.rows['2'],original['2'])
            self.assertIsNot(self.activity.rows['3'],original['3'])
            self.assertEqual(state.call_count,2)
            self.assertEqual([c.args[0] for c in self.g.disconnect.call_args_list],
                             ['activity-row-1','activity-row-3'])
            self.g.gtk_box_reorder_child.assert_called_once_with(1,self.activity.rows['3']['root'],1)


# ==========================================
# Function: Protect transient control ownership and the generic editor layout.
# Method: Exercise the real builder transformation and the cleanup path with lightweight native doubles.
# ==========================================
class SurfaceTests(unittest.TestCase):
    # ==========================================
    # Function: Avoid copying a long message to decide whether its editor hint belongs on screen.
    # Method: Simulate an IME buffer transition and verify that only the character count is read.
    # ==========================================
    def test_body_hint_tracks_native_preedit_and_text(self):
        from maildesk.gtk_native import GtkNative
        g = Mock()
        g.gtk_text_view_get_buffer.return_value = 41
        g.gtk_text_buffer_get_char_count.return_value = 0
        GtkNative.bind_text_hint(g,10,11,12,'draft')
        handlers = {call.args[1]:call.args[2] for call in g.connect.call_args_list}
        g.gtk_widget_set_visible.assert_called_with(12,True)
        handlers['preedit-changed'](11,b'ni',None)
        g.gtk_widget_set_visible.assert_called_with(12,False)
        g.gtk_text_buffer_get_char_count.return_value = 3000000
        handlers['preedit-changed'](11,b'',None)
        handlers['changed'](41,None)
        g.gtk_widget_set_visible.assert_called_with(12,False)
        g.gtk_text_buffer_get_char_count.return_value = 0
        handlers['changed'](41,None)
        g.gtk_widget_set_visible.assert_called_with(12,True)
        g.gtk_overlay_set_overlay_pass_through.assert_called_once_with(10,12,1)
        g.text.assert_not_called()

    # ==========================================
    # Function: Verify all builder menu links survive conversion into same-window controls.
    # Method: Parse the production interface and require every anchor and target to resolve once.
    # ==========================================
    def test_builder_links(self):
        broker = NativeSurfaces.__new__(NativeSurfaces)
        xml,(popovers,links) = broker.prepare_builder((ASSETS/'main.ui').read_text(encoding='utf-8'))
        ui = ET.fromstring(xml)
        self.assertEqual(set(popovers), {name for _,name in links})
        for anchor,target in links:
            self.assertEqual(len(ui.findall(f".//object[@id='{anchor}'][@class='GtkToggleButton']")),1)
            self.assertEqual(len(ui.findall(f".//object[@id='{target}'][@class='GtkPopover']")),1)
        note = ET.fromstring(editor_form_xml([])).find('.//object[@id="note"]')
        self.assertEqual(note.find('property[@name="wrap-mode"]').text,'word-char')

    # ==========================================
    # Function: Prevent a late menu anchor destroy from accessing a freed overlay.
    # Method: Verify materialized menus retire before their root and a second shutdown has no effect.
    # ==========================================
    def test_shutdown_disposes_only_materialized_menus(self):
        broker = NativeSurfaces.__new__(NativeSurfaces)
        broker.stopping = False
        broker.states = {1:{'kind':'menu','frame':44},2:{'kind':'menu','frame':None},3:{'kind':'dialog','frame':55}}
        broker.opened = [3,1]
        broker.roots = {8:{'group':'main','gesture':30,'layout_source':0}}
        calls = Mock()
        broker.close, broker.dispose, broker.retire, broker.g = calls.close, calls.dispose, calls.retire, calls.g
        broker.shutdown()
        broker.shutdown()
        self.assertEqual([(item[0],item[1]) for item in calls.mock_calls],
                         [('close',(1,)),('close',(3,)),('dispose',(1,)),('retire',('main',)),('g.g_object_unref',(30,))])
