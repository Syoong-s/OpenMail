"""Validated local palette roles and background-only panel transparency."""
from .i18n import text as _tr
import ctypes as C
import re
import time
from .message_style import BUBBLE_KEYS,BUBBLE_DEFAULTS,bubble_colors,bubble_palette
from .ui_typography import DEFAULT_FONT_SIZE,font_size,font_stylesheet,apply_font

ROLES=('canvas','panel','surface','text','accent','border')
LABELS={'canvas':_tr('工作区背景'),'panel':_tr('侧栏与列表'),'surface':_tr('卡片与弹层'),'text':_tr('界面文字'),'accent':_tr('强调色'),'border':_tr('边框与分隔线')}
PRESETS={
    'codex':(_tr('清晰深色'),('#191a1d','#202125','#28292e','#edeef2','#aab4ff','#2c2d33')),
    'graphite':(_tr('石墨'),('#18191c','#242528','#2e2f33','#e5e7eb','#a9b9ef','#41434a')),
    'ocean':(_tr('深海'),('#111a24','#1b2b3b','#263b50','#e2edf6','#80b9e8','#3b536b')),
    'forest':(_tr('苔绿'),('#151d19','#223129','#304137','#e0ebe4','#8cc9a5','#43584b')),
    'plum':(_tr('暮紫'),('#1c1823','#2d2538','#3b3049','#eee5f5','#c0a0e3','#564562')),
    'paper':(_tr('浅纸'),('#ffffff','#f6f7f9','#ffffff','#252631','#505bc4','#f1f2f5'))}

# ==========================================
# Function: Bound a durable percentage even if imported preferences are malformed.
# Method: Accept numeric inputs only and fall back to a safe readable default.
# ==========================================
def percent(value,default=100,low=20):
    try:return min(100,max(low,int(value)))
    except (ValueError,TypeError,OverflowError):return default

# ==========================================
# Function: Validate all palette values before they become native CSS.
# Method: Allow only full RGB hex tokens, never interpolated CSS expressions.
# ==========================================
def palette(values):
    clean={}
    for role in ROLES:
        value=values.get('color_'+role,'')
        if not isinstance(value,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',value):raise ValueError(LABELS[role]+_tr(' 请填写 #RRGGBB 颜色'))
        clean[role]=value.lower()
    return clean

# ==========================================
# Function: Project a durable scheme onto the named native palette roles.
# Method: Resolve saved themes/presets and validate font, contrast and opacity values.
# ==========================================
def preferences(store,system_theme='dark'):
    selected_theme=store.preference('theme','dark')
    theme=system_theme if selected_theme=='system' else selected_theme
    if theme not in ('light','dark'):theme='dark'
    scheme=store.preference('appearance_scheme','original')
    if scheme not in (*PRESETS,'custom','original'):scheme='original'
    colors=PRESETS.get(scheme,PRESETS['paper' if theme=='light' else 'codex'])[1]
    result={key:store.preference(key,default) for key,default in [('ui_font_size',DEFAULT_FONT_SIZE),('panel_opacity',100),('window_opacity',100),('appearance_contrast',110),('attachment_open_width',700),('attachment_auto_expand',True)]}
    result['appearance_scheme']=scheme
    from .window_workspace import attachment_width
    result['attachment_open_width']=attachment_width(result['attachment_open_width'])
    result['appearance_contrast']=contrast_level(result['appearance_contrast'])
    result['ui_font_size']=font_size(result['ui_font_size'])
    result['panel_opacity']=percent(result['panel_opacity']);result['window_opacity']=percent(result['window_opacity'],low=50)
    for role,value in zip(ROLES,colors):
        selected=store.preference('color_'+role,value) if scheme=='custom' else value
        result['color_'+role]=selected.lower() if isinstance(selected,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',selected) else value
    for index,key in enumerate(BUBBLE_KEYS):
        default=BUBBLE_DEFAULTS[theme][index]
        value=store.preference(key,default)
        value=value.lower() if isinstance(value,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',value) else default
        # Save also writes unchanged defaults. Resolve those again when the OS switches appearance.
        if selected_theme=='system' and value in (BUBBLE_DEFAULTS['light'][index],BUBBLE_DEFAULTS['dark'][index]):
            value=default
        result[key]=value
    return result

# ==========================================
# Function: Bound readable UI contrast without altering stored RGB colors.
# Method: Accept70–150 percent and keep110 percent as the clearer default.
# ==========================================
def contrast_level(value):
    try:return max(70,min(150,int(value)))
    except (TypeError,ValueError,OverflowError):return 110

# ==========================================
# Function: Blend two validated RGB roles without interpolating CSS.
# Method: Clamp channels after linear per-channel interpolation.
# ==========================================
def blend(a,b,amount):
    return '#'+''.join(f'{max(0,min(255,round(int(a[i:i+2],16)*(1-amount)+int(b[i:i+2],16)*amount))):02x}' for i in (1,3,5))

# ==========================================
# Function: Increase text/surface separation while preserving custom hues and identities.
# Method: Darken dark canvases, lighten text/borders, and reverse the transform for light themes or lower contrast.
# ==========================================
def effective_palette(values):
    c=palette(values);level=contrast_level(values.get('appearance_contrast',110))/100;dark=sum(int(c['canvas'][i:i+2],16) for i in (1,3,5))<384
    if dark:
        c['canvas']=blend(c['canvas'],'#000000',1-1/level);c['panel']=blend(c['panel'],'#000000',1-1/(level**.5))
        c['text']=blend(c['text'],'#ffffff',max(0,level-1)*.8) if level>=1 else blend(c['text'],c['surface'],(1-level)*.7)
        c['border']=blend(c['border'],'#ffffff',max(0,level-1)*.45) if level>=1 else blend(c['border'],c['canvas'],1-level)
    else:
        c['canvas']=blend(c['canvas'],'#ffffff',max(0,level-1)*.4);c['text']=blend(c['text'],'#000000',1-1/level);c['border']=blend(c['border'],'#000000',1-1/(level**.7))
    return c

# ==========================================
# Function: Express a validated RGB token with bounded background alpha.
# Method: Leave foreground/text opacity fully opaque.
# ==========================================
def rgba(color,opacity):return 'rgba('+','.join(str(int(color[i:i+2],16)) for i in (1,3,5))+','+str(opacity/100)+')'

# ==========================================
# Function: Apply named desktop colors and independent message backgrounds.
# Method: Keep mail text, custom bubbles and the heatmap scoped separately from control styling.
# ==========================================
def stylesheet(values):
    from .activity_style import stylesheet as activity_stylesheet
    from .semantic_style import stylesheet as semantic_stylesheet
    colors = effective_palette(values)
    rules = [semantic_stylesheet(colors, percent(values['panel_opacity'])), activity_stylesheet(colors)]
    rules.append('.avatar-history-bubble, button.avatar-unread-bubble { font-size: 9px; }\n')
    for direction, own in [('own', True), ('other', False)]:
        bubble = bubble_palette(values, own)
        rules.append(f"""
.message-{direction} {{ background: {bubble['surface']}; border-color: {rgba(bubble['text'], 9)}; }}
.message-{direction} .message-text, .message-{direction} button.message-text label {{
    color: {bubble['text']};
}}
.message-{direction} .history-badge {{ background: {rgba(bubble['text'], 11)}; }}
""")
    return ''.join(rules)


# ==========================================
# Function: Reuse one theme provider and apply an explicitly staged or saved appearance.
# Method: Reuse palette/font providers and transparent brand variants, preserve live drag drawing and keep Cancel rollback possible.
# ==========================================
def apply(app,values=None):
    g=app.g;values=values or preferences(app.service.store,getattr(app,'system_theme','dark'));old=getattr(app,'palette_provider',None)
    size=font_size(values.get('ui_font_size',DEFAULT_FONT_SIZE));apply_font(app,size)
    source=font_stylesheet(stylesheet(values),size);provider=old or g.gtk_css_provider_new()
    if not old or source!=getattr(app,'palette_css_source',None):
        encoded=source.encode()
        if not g.gtk_css_provider_load_from_data(provider,encoded,len(encoded),None):raise ValueError(_tr('配色样式无法载入'))
        if not old:g.gtk_style_context_add_provider_for_screen(g.gdk_screen_get_default(),provider,650)
        app.palette_css_source=source
    app.palette_provider=provider;app.message_style_values=bubble_colors(values);colors=effective_palette(values)
    if getattr(app,'brand_image',None):
        from pathlib import Path
        panel=blend(colors['canvas'],colors['panel'],percent(values['panel_opacity'])/100)
        mark='brand-on-dark.svg' if sum(int(panel[index:index+2],16) for index in (1,3,5))<384 else 'brand-on-light.svg'
        g.gtk_image_set_from_pixbuf(app.brand_image,g.icon_pixels(Path(__file__).parent/'desktop_assets'/mark,28))
    global_signature=tuple(colors[key] for key in ('canvas','surface','text','border','accent'))
    message_signature=tuple(app.message_style_values.values())
    global_changed=getattr(app,'reader_palette_signature',None)!=global_signature
    message_changed=getattr(app,'message_palette_signature',None)!=message_signature
    old_colors=getattr(app,'reader_palette',None)
    app.reader_palette_signature=global_signature;app.reader_palette=colors;app.message_palette_signature=message_signature
    if old_colors!=colors and getattr(app,'application',None):
        from .windows_frame import refresh_window_frames
        refresh_window_frames(app)
    heatmap=getattr(getattr(app,'activity',None),'heatmap',None)
    if heatmap:g.gtk_widget_queue_draw(heatmap.widget)
    if global_changed or message_changed:
        app.reader_theme_global_pending=bool(getattr(app,'reader_theme_global_pending',False) or global_changed)
        app.reader_theme_message_pending=bool(getattr(app,'reader_theme_message_pending',False) or message_changed)
        app.reader_theme_pending=time.monotonic()+.18
    g.gtk_widget_set_opacity(app.window,percent(values['window_opacity'],low=50)/100)

# ==========================================
# Function: Refresh active HTML colors only after appearance changes settle.
# Method: Use the existing desktop tick; never re-open inactive file engines or recolor native PDF pages.
# ==========================================
def refresh_readers(app):
    pending=getattr(app,'reader_theme_pending',0)
    if not pending or time.monotonic()<pending or app.closing:return
    global_changed=getattr(app,'reader_theme_global_pending',False);message_changed=getattr(app,'reader_theme_message_pending',False)
    app.reader_theme_pending=0;app.reader_theme_global_pending=False;app.reader_theme_message_pending=False;readers=[]
    if not (global_changed or message_changed):return
    for card in list(getattr(app,'conversation_cards',{}).values())+list(getattr(getattr(app,'chat_surface',None),'conversation_cards',{}).values()):
        readers.extend(card.get('body_readers',[]))
        for quote in card.get('quote_cards',[]):readers.extend(quote.get('readers',[]))
    if global_changed and app.document:readers.append(app.document.engine)
    seen=set()
    for reader in readers:
        if reader and id(reader) not in seen and not getattr(reader,'closed',False) and hasattr(reader,'reload'):
            seen.add(id(reader));reader.reload()
