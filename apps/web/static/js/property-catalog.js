/* Tenant-scoped catalog editor, with a bounded selection workflow. */
(() => {
  'use strict';
  const root = document.querySelector('#catalog-app');
  if (!root || !root.dataset.bot) return;
  const $ = id => document.getElementById(`catalog-${id}`);
  let mode = 'codes', draft = '', rows = [], page = 1, pdfPage = 1, pdfPages = 0, pdfUrl = '', busy = false;
  const api = `/api/tenants/${encodeURIComponent(root.dataset.bot)}/catalogs`;
  const csrf = root.dataset.csrf;
  const sharedNumberFormat = window.Advisor24NumberFormat;
  const number = new Intl.NumberFormat('fa-IR');
  const formatNumber = value => number.format(Number(value));
  const formatMoney = value => sharedNumberFormat ? sharedNumberFormat.formatMoney(value) : (value === null || value === undefined || value === '' || Number.isNaN(Number(value)) ? '' : number.format(Number(value)));
  const parseNumber = value => sharedNumberFormat ? sharedNumberFormat.parseNumericInput(value) : (() => {
    const digits=String(value).replace(/[۰-۹]/g,digit=>'۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)).replace(/[٠-٩]/g,digit=>'٠١٢٣٤٥٦٧٨٩'.indexOf(digit)).replace(/[^0-9]/g,'');
    return digits ? Number(digits) : null;
  })();
  const status = (message, error = false) => { $('status').textContent = message; $('status').className = error ? 'notice error' : 'notice info'; };
  function invalidatePreview() {
    pdfUrl = ''; pdfPages = 0; pdfPage = 1; $('pdf').src = 'about:blank'; $('pdf').hidden = true;
    $('download').hidden = true; $('download').removeAttribute('href'); $('preview-empty').hidden = false;
    $('page-count').textContent = ''; updatePages();
  }
  async function request(path, data) {
    const response = await fetch(api + path, data ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({csrf_token:csrf, ...data})} : {});
    let result; try { result = await response.json(); } catch (_) { throw Error('پاسخ سرور خوانا نیست؛ دوباره تلاش کنید.'); }
    if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'داده‌های فرم نامعتبر است.');
    return result;
  }
  async function perform(task) {
    if (busy) return;
    busy = true; root.setAttribute('aria-busy','true');
    const buttons = [...root.querySelectorAll('button')].map(button => [button, button.disabled]);
    buttons.forEach(([button]) => button.disabled = true);
    try { await task(); } catch (error) { status(error.message, true); }
    finally { busy = false; root.removeAttribute('aria-busy'); buttons.forEach(([button,disabled]) => button.disabled = disabled); updatePages(); updateLayout(); }
  }
  function element(tag, value) { const node = document.createElement(tag); if (value !== undefined) node.textContent = value; return node; }
  function input(name, label, type, parent, value, options) {
    const wrapper = element('label', label); let field;
    if (type === 'select') {
      field = element('select');
      (options || []).forEach(([key, title]) => { const option = element('option', title); option.value = key; field.append(option); });
    } else { field = element('input'); field.type = type === 'opacity' ? 'number' : type; }
    field.name = name;
    if (type === 'checkbox') field.checked = Boolean(value); else field.value = value ?? '';
    if (type === 'number') { field.min = name === 'notes_lines' ? '1' : '0'; field.max = name === 'notes_lines' ? '5' : '1000000000000'; }
    wrapper.append(field); parent.append(wrapper); return field;
  }
  const settingsGroups = [
    ['هویت و سربرگ',[['title','عنوان کاتالوگ','text'],['advisor_name','نام نمایشی مشاور','text'],['business_name','نام کسب‌وکار','text'],['phone','شماره تماس','text'],['slogan','شعار کوتاه پاورقی','text']]],
    ['چیدمان صفحه',[['orientation','جهت صفحه','orientation'],['columns','تعداد ستون در هر صفحه','columns'],['rows','تعداد سطر در هر صفحه','rows'],['content_density','تراکم اطلاعات','density'],['font_size_mode','اندازه فونت کارت‌ها','font_size'],['font_size_override','اندازهٔ عددی پیشرفته (۶٫۵ تا ۱۲ پوینت)','number'],['image_proportion','سهم تصویر از ارتفاع کارت','image_proportion'],['notes_lines','خطوط یادداشت هر آگهی','number']]],
    ['رنگ و تصویر',[['primary','رنگ اصلی','color'],['accent','رنگ تأکیدی','color'],['image_fit','چینش تصویر','fit'],['description_length','حداکثر نویسهٔ توضیحات','number']]],
    ['نمایش اطلاعات',[['show_price','قیمت','checkbox'],['show_description','توضیحات','checkbox'],['show_amenities','امکانات','checkbox'],['show_contact','اطلاعات تماس','checkbox'],['show_images','تصویر آگهی','checkbox']]],
    ['واترمارک',[['watermark_enabled','فعال‌سازی واترمارک','checkbox'],['watermark_text','متن واترمارک','text'],['watermark_logo','استفاده از لوگو به‌جای متن','checkbox'],['watermark_opacity','شفافیت (۰٫۰۳ تا ۰٫۲۵)','opacity'],['watermark_position','محل','position'],['watermark_size','اندازه (۱۸ تا ۶۰)','number'],['watermark_rotation','چرخش (۶۰- تا ۶۰)','number']]]
  ];
  const orientationOptions = [['landscape','افقی — Landscape'],['portrait','عمودی — Portrait']];
  const countOptions = [['1','۱'],['2','۲'],['3','۳'],['4','۴']];
  const otherOptions = {columns:countOptions,rows:countOptions,density:[['summary','خلاصه'],['standard','استاندارد'],['full','کامل']],font_size:[['auto','خودکار'],['small','کوچک'],['medium','متوسط'],['large','بزرگ']],image_proportion:[['20','۲۰٪'],['25','۲۵٪'],['30','۳۰٪'],['35','۳۵٪'],['40','۴۰٪']],fit:[['cover','برش متوازن'],['contain','نمایش کامل']],position:[['center','وسط صفحه'],['bottom','پایین صفحه']]};
  function updateLayout() {
    const form = $('settings'), result = $('layout-result'), warning = $('layout-warning');
    if (!form.elements.columns || !result) return;
    const columns=Number(form.elements.columns.value), rows=Number(form.elements.rows.value);
    const notes=Number(form.elements.notes_lines.value), density=form.elements.content_density.value;
    const landscape=form.elements.orientation.value==='landscape';
    const width=landscape?841.89:595.28, height=landscape?595.28:841.89;
    const cardWidth=(width-48-(columns-1)*10)/columns;
    const cardHeight=(height-90-30-(rows-1)*10)/rows;
    const image=cardHeight*Number(form.elements.image_proportion.value||30)/100;
    const requested=Number(form.elements.font_size_override.value)||{auto:{summary:8,standard:9,full:10},small:7,medium:8.5,large:10.5}[form.elements.font_size_mode.value];
    const noteHeight=12+notes*(columns*rows>=9?8.5:10);
    const textHeight=cardHeight-6-image-5-noteHeight;
    const valid=columns*rows<=12 && cardWidth>=145 && image>=31 && textHeight>=2*(Math.min(requested,6.5)+2);
    result.textContent=`مجموع: ${formatNumber(columns*rows)} آگهی در هر صفحه`;
    warning.hidden=valid;
    warning.textContent=valid?'':'فضای فیزیکی کارت برای تصویر، متن پایه یا خطوط یادداشت کافی نیست؛ جهت صفحه، سطر، ستون، تصویر یا یادداشت را تنظیم کنید.';
    $('generate').disabled=!valid;
    form.querySelector('button[type=submit]').disabled=!valid;
    return valid;
  }
  function settingsForm(settings) {
    $('settings-groups').replaceChildren();
    settingsGroups.forEach(([title, fields], index) => {
      const section = element('details'); section.className='catalog-settings-group'; section.open = index < 2;
      section.append(element('summary', title));
      const grid = element('div'); grid.className = 'catalog-form-grid';
      fields.forEach(([key,label,type]) => {
        const choices = type === 'orientation' ? orientationOptions : otherOptions[type];
        const field = input(key,label,choices ? 'select' : type,grid,settings[key],choices);
        if (key === 'description_length') { field.min='0'; field.max='300'; }
        if (key === 'font_size_override') { field.min='6.5'; field.max='12'; field.step='.1'; field.placeholder='خالی = خودکار'; }
        if (key === 'watermark_size') { field.min='18'; field.max='60'; }
        if (key === 'watermark_rotation') { field.min='-60'; field.max='60'; }
        if (key === 'watermark_opacity') { field.min='.03'; field.max='.25'; field.step='.01'; }
        if (type === 'text') field.maxLength = key==='phone'?40:key==='watermark_text'?70:key==='slogan'?120:100;
      });
      if (title === 'چیدمان صفحه') {
        const summary=element('p'); summary.className='catalog-layout-result';
        const output=element('output'); output.id='catalog-layout-result'; output.setAttribute('aria-live','polite'); summary.append(output); grid.append(summary);
        const warning=element('p'); warning.id='catalog-layout-warning'; warning.className='notice warning catalog-layout-warning'; warning.hidden=true; warning.setAttribute('role','alert'); grid.append(warning);
      }
      section.append(grid); $('settings-groups').append(section);
    });
    updateLayout();
  }
  function settingsValues() {
    const result = {};
    $('settings').querySelectorAll('input[name],select[name]').forEach(field => {
      result[field.name] = field.type === 'checkbox' ? field.checked : field.type === 'number' ? (field.value === '' && field.name === 'font_size_override' ? null : Number(field.value)) : field.value;
    });
    return result;
  }
  function quantity(value) {
    if (value === null || value === undefined || value === '') return '';
    const normalized=String(value).replace(/[۰-۹]/g,digit=>'۰۱۲۳۴۵۶۷۸۹'.indexOf(digit)).replace(/[٠-٩]/g,digit=>'٠١٢٣٤٥٦٧٨٩'.indexOf(digit)).replace(/[٬,]/g,'');
    return /^\d+(?:\.\d+)?$/.test(normalized)?formatNumber(normalized):String(value);
  }
  function renderRows() {
    invalidatePreview(); $('selection').replaceChildren(); $('count').textContent = `${formatNumber(rows.length)} آگهی`;
    rows.forEach((property,index) => {
      const line=element('div'); line.className='catalog-item'; const info=element('div');
      info.append(element('strong',property.title || 'آگهی ملک'),element('small',`کد ${property.code} · ${property.area_name || property.city || 'موقعیت ثبت نشده'}`));
      const details=[property.price!=null?`قیمت ${quantity(property.price)} تومان`:'',property.price_per_square_meter!=null?`هر متر ${quantity(property.price_per_square_meter)} تومان`:'',property.area!=null?`${quantity(property.area)} متر`:''].filter(Boolean);
      if(details.length)info.append(element('small',details.join(' · '))); line.append(info);
      [['↑','بالا',-1],['↓','پایین',1],['حذف','حذف از این کاتالوگ',0]].forEach(([label,title,delta]) => {
        const button=element('button',label);button.className='button ghost small';button.type='button';button.title=title;button.setAttribute('aria-label',`${title} ${property.code}`);
        button.onclick=()=>{if(delta===0)rows.splice(index,1);else if(rows[index+delta])[rows[index],rows[index+delta]]=[rows[index+delta],rows[index]];renderRows();};line.append(button);
      }); $('selection').append(line);
    });
    if(!rows.length)$('selection').append(element('p','آگهی موجودی برای تولید انتخاب نشده است.'));
  }
  function filterValues() {
    const result={};
    ['filters','advanced-filters'].forEach(containerId => $(containerId).querySelectorAll('input,select').forEach(field => {
      if (field.multiple) { const values=Array.from(field.selectedOptions).map(option=>option.value); if(values.length)result[field.name]=values; }
      else if(field.name==='deed_types'){if(field.value)result[field.name]=[field.value];}
      else if(field.type==='checkbox'){if(field.checked)result[field.name]=true;}
      else if(field.value!==''){
        const value=field.dataset.numeric==='true'?parseNumber(field.value):field.type==='number'?Number(field.value):field.value;
        if(field.dataset.numeric==='true'&&(!Number.isSafeInteger(value)||value<1))throw Error('مقدار فیلتر عددی معتبر نیست.');
        result[field.name]=value;
      }
    }));
    return result;
  }
  function addSelect(parent,name,label,choices,{multiple=false}={}) {
    const field=input(name,label,'select',parent,'',choices); field.multiple=multiple; if(multiple)field.size=4; return field;
  }
  function renderFilters(filters) {
    const basic=$('filters'), advanced=$('advanced-filters'); basic.replaceChildren();advanced.replaceChildren();
    addSelect(basic,'trade','نوع معامله',[['','همه'],...filters.trades.map(item=>[item.value,item.label])]);
    addSelect(basic,'ptype','نوع ملک',[['','همه'],...filters.property_types.map(item=>[item.value,item.label])]);
    const areas=addSelect(basic,'area_ids','مناطق',filters.areas.map(item=>[item.value,item.label]),{multiple:true});
    areas.size=4; $('area-note').textContent=filters.area_source_error||'مناطق از منبع همین بات دریافت می‌شوند.';
    addSelect(basic,'deed_types','نوع سند',[['','همه'],...(filters.deed_types||[]).map(item=>[item.value,item.label])]);
    [['price','قیمت'],['space','متراژ'],['rooms','اتاق'],['floor','طبقه'],['total_floors','کل طبقات'],['units','واحد در طبقه']].forEach(([key,label])=>['min','max'].forEach(bound=>{
      const field=input(`${key}_${bound}`,`${bound==='min'?'حداقل':'حداکثر'} ${label}`,'text',advanced,'');
      field.inputMode='numeric';field.dir='ltr';field.dataset.numeric='true';
      if (key === 'price') {
        field.dataset.priceBound = `${key}_${bound}`;
        const formatInput = () => {
          const start = field.selectionStart ?? field.value.length;
          const digitsBefore = (field.value.slice(0, start).match(/[0-9۰-۹٠-٩]/g) || []).length;
          const raw = parseNumber(field.value);
          const formatted = raw === null ? '' : formatMoney(raw);
          field.value = formatted;
          if (document.activeElement === field) {
            let seen = 0, caret = 0;
            while (caret < formatted.length && seen < digitsBefore) {
              if (/\d/.test(formatted[caret]) || /[۰-۹]/.test(formatted[caret]) || /[٠-٩]/.test(formatted[caret])) seen += 1;
              caret += 1;
            }
            field.setSelectionRange(caret, caret);
          }
        };
        field.addEventListener('input', formatInput);
        field.addEventListener('blur', formatInput);
        field.addEventListener('change', formatInput);
      } else {
        field.addEventListener('blur',()=>{if(field.value.trim()&&Number.isSafeInteger(parseNumber(field.value)))field.value=quantity(parseNumber(field.value));});
      }
    }));
    [['elevator','آسانسور'],['parking','پارکینگ'],['warehouse','انباری'],['installation','تأسیسات'],['luxury','لوکس'],['ocasion','موقعیت ویژه'],['urgent','فوری']].forEach(([key,label])=>input(key,label,'checkbox',advanced,false));
  }
  async function select(more=false) {
    status(`در حال دریافت آگهی‌ها از API/کش (صفحه ${page})…`);
    if(!more){page=1;draft='';}
    const data={page,previous_draft:more?draft:undefined};
    if(mode==='codes')data.codes=$('codes').value;else if(mode==='saved')data.saved_link=$('saved-link').value;else data.filters=filterValues();
    const result=await request('/select',data); draft=result.draft_id; rows=result.selection.properties; renderRows();
    const selected=result.selection, missing=[...selected.missing_codes,...selected.invalid_codes];
    const failures=selected.errors.filter(issue=>issue.reason!=='invalid_code');
    const incomplete=rows.filter(property=>!property.area||!property.area_name&&!property.city||!property.rooms||
      property.price==null&&property.deposit==null&&property.rent==null||!property.title).map(property=>property.code);
    const notes=[];
    if(missing.length)notes.push(`کدهای ناموجود یا نامعتبر: ${missing.join('، ')}`);
    if(failures.length)notes.push('دریافت جزئیات بعضی آگهی‌ها کامل نشد؛ برای تولید، انتخاب را دوباره دریافت کنید.');
    if(incomplete.length)notes.push(`اطلاعات پایهٔ این کدها در منبع جزئیات هم کامل نبود: ${incomplete.join('، ')}؛ فیلدهای واقعاً ناموجود در PDF حذف می‌شوند.`);
    $('unavailable').hidden=!notes.length; $('unavailable').textContent=notes.join(' | ');
    $('ack-label').hidden=!missing.length; $('ack').checked=false; $('more').hidden=!selected.has_more;
    page+=1; status(`انتخاب آماده است؛ ${formatNumber(rows.length)} آگهی در پیش‌نویس قرار دارد.`);
  }
  function updatePages(){ $('prev').disabled=pdfPage<=1;$('next').disabled=pdfPage>=pdfPages;$('page').textContent=pdfPages?`${formatNumber(pdfPage)} / ${formatNumber(pdfPages)}`:'—'; }
  function showPage(){ $('pdf').src=`${pdfUrl}#page=${pdfPage}&zoom=page-fit`;updatePages(); }
  $('bot').onchange=()=>{location.href='/panel/catalogs?bot_id='+encodeURIComponent($('bot').value);};
  root.querySelectorAll('[data-mode]').forEach(button=>button.onclick=()=>{mode=button.dataset.mode;root.querySelectorAll('[data-mode]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));$('code-fields').hidden=mode!=='codes';$('filter-fields').hidden=mode!=='filters';$('saved-fields').hidden=mode!=='saved';$('more').hidden=true;});
  $('select').onclick=()=>perform(()=>select(false)); $('more').onclick=()=>perform(()=>select(true));
  $('reset-filters').onclick=()=>{$('filters').querySelectorAll('select').forEach(field=>field.selectedIndex=0);$('advanced-filters').querySelectorAll('input,select').forEach(field=>{if(field.type==='checkbox')field.checked=false;else field.value='';});};
  $('settings').addEventListener('input',()=>{invalidatePreview();updateLayout();status('تنظیمات تغییر کرده است؛ برای دیدن خروجی جدید PDF را دوباره تولید کنید.');});
  $('settings').addEventListener('change',()=>{invalidatePreview();updateLayout();});
  $('settings').onsubmit=event=>{event.preventDefault();perform(async()=>{if(!updateLayout())throw Error('چیدمان صفحه خوانا نیست.');if(!confirm('تنظیمات کاتالوگ این بات ذخیره شود؟'))return;await request('/settings',{settings:settingsValues()});status('تنظیمات کاتالوگ ذخیره شد.');});};
  async function logo(remove=false){const data=new FormData();data.append('csrf_token',csrf);if(!remove){const file=$('logo').files[0];if(!file)throw Error('ابتدا فایل لوگو را انتخاب کنید.');data.append('logo',file);}const response=await fetch(api+'/logo',{method:'POST',body:data});const result=await response.json();if(!response.ok)throw Error(result.detail||'ذخیره لوگو انجام نشد.');invalidatePreview();$('logo-status').textContent=result.has_logo?'لوگو ثبت شده':'بدون لوگو';status('لوگوی کاتالوگ به‌روزرسانی شد؛ خروجی جدید را تولید کنید.');}
  $('upload-logo').onclick=()=>perform(()=>logo()); $('remove-logo').onclick=()=>perform(()=>logo(true));
  $('generate').onclick=()=>perform(async()=>{if(!updateLayout())throw Error('چیدمان صفحه خوانا نیست.');if(!draft||!rows.length)throw Error('ابتدا آگهی‌های موجود را انتخاب کنید.');status('در حال تولید PDF؛ لطفاً منتظر بمانید…');const result=await request('/generate',{draft_id:draft,codes:rows.map(property=>property.code),settings:settingsValues(),acknowledge_missing:$('ack').checked});pdfPages=result.pages;pdfPage=1;pdfUrl=result.preview;showPage();$('pdf').hidden=false;$('preview-empty').hidden=true;$('download').hidden=false;$('download').href=result.download;$('page-count').textContent=`${formatNumber(pdfPages)} صفحه`;status('PDF آماده شد؛ پیش‌نمایش همان فایل نهایی است و می‌توانید آن را دانلود کنید.');});
  $('prev').onclick=()=>{if(pdfPage>1){pdfPage--;showPage();}}; $('next').onclick=()=>{if(pdfPage<pdfPages){pdfPage++;showPage();}};
  perform(async()=>{
    const settings=await request('/settings');settingsForm(settings.settings);$('logo-status').textContent=settings.has_logo?'لوگو ثبت شده':'بدون لوگو';$('workspace').hidden=false;status('آمادهٔ انتخاب آگهی‌ها');
    try {
      const options=await request('/options');$('limits').textContent=`حداکثر ${formatNumber(options.max_properties)} آگهی و ${formatNumber(options.max_pages)} صفحه در هر کاتالوگ؛ فایل‌ها ۲۴ ساعت نگه‌داری می‌شوند.`;
      renderFilters(options.filters);
      options.links.forEach(link=>{const option=element('option',link.title);option.value=link.id;$('saved-link').append(option);});
    } catch (_) { status('تنظیمات آماده است، اما دریافت فیلترهای جست‌وجو ناموفق بود. انتخاب با کد همچنان در دسترس است.',true); }
  });
})();
