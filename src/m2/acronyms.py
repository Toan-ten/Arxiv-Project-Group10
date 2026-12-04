"""Bounded source-defined acronym forms, independent state for every render.

Literal, provider-specific definitions and bounded usage state are supported.
No package execution, guessed key text or interpreter for unknown style hooks.
"""
import re
from .latex import ParseError, command, group, options, skip_space, environment, literal_input_filename, mask_literals, mask_root_inline_verbatim, normalize

def active_forms(text):
    return bool(TOKEN.search(mask_root_inline_verbatim(mask_literals(text))))


def validate_form(text, depth=0):
    """Forms may contain literal prose, math, citations and transparent fonts."""
    if depth>20:raise ParseError('Acronym form depth limit')
    pos=0
    while pos<len(text):
        if text[pos]=='{':
            value,pos=group(text,pos);validate_form(value,depth+1)
        elif text[pos]=='$':
            token='$$' if text.startswith('$$',pos) else '$';end=text.find(token,pos+len(token))
            if end<0:raise ParseError('Unclosed acronym form math')
            if active_forms(text[pos:end]):raise ParseError('Recursive acronym in form math')
            pos=end+len(token)
        elif text[pos]=='\\':
            name,end=command(text,pos)
            if name in {'textbf','textit','emph','textrm','textsf','texttt','textsc','textnormal','textup','textsl','textsuperscript','textsubscript','text','mbox','ensuremath'}:
                value,pos=group(text,end)
                if name!='ensuremath':validate_form(value,depth+1)
                elif active_forms(value):raise ParseError('Recursive acronym in form math')
            elif name in {"'", '"', '`', '^', '~', '=', '.', 'c', 'v', 'u', 'H', 'r', 'd', 'k'}:
                start=skip_space(text,end)
                if text[start:start+1]=='{':value,pos=group(text,start)
                else:value=text[start:start+1];pos=start+1
                if not re.fullmatch('[A-Za-z]',value):raise ParseError('Unsupported compound acronym accent')
            elif name in {'small','footnotesize','scriptsize','normalsize','tiny','bfseries','itshape','scshape','rmfamily','sffamily','normalfont'}:pos=end
            elif name in {'ref','eqref','cref','Cref'}:
                _,pos=group(text,end)
            elif re.fullmatch(r'[cC]ite[A-Za-z]*',name):
                end+=int(text[end:end+1]=='*');end=options(text,options(text,end));keys,pos=group(text,end)
                from .latex import citation_keys
                citation_keys(chr(92)+name+'{'+keys+'}')
            elif name in {'%','&','_','#','$','{','}',' ', ',',';','!'}:pos=end
            else:raise ParseError('Unsupported command in acronym form: '+name)
        else:pos+=1

ACRONYM = {}
for base,mode in [('ac','auto'),('acs','short'),('acl','long'),('acf','full'),('acfi','full'),('acsu','short_used'),('aclu','long_used')]:
    for plural in (False,True):
        if base.endswith('u') and plural:continue
        name=base+('p' if plural else '')
        ACRONYM[name]=(mode,plural,False)
        if base not in {'acs','acsp','acsu'}:ACRONYM[name[0].upper()+name[1:]]=(mode,plural,True)
ACRO={}
for base,mode in [('acs','short'),('acl','long'),('acf','full'),('ac','auto')]:
    for plural in (False,True):
        for capital in (False,True):
            name=base+('p' if plural else '')
            if capital:name=name[0].upper()+name[1:]
            ACRO[name]=(mode,plural,capital)
GLS={}
for base,mode in [('gls','auto'),('acrshort','short'),('acrlong','long'),('acrfull','full'),('glsentryshort','short'),('glsentrylong','long'),('glsentryfull','full'),('glsfmtshort','short'),('glsfmtlong','long'),('glsfmtfull','full')]:
    for plural in (False,True):
        for capital in (False,True):
            name=base+('pl' if plural else '')
            if capital:name=name[0].upper()+name[1:]
            GLS[name]=(mode,plural,capital)
SHORTCUTS={name:('gls'+('pl' if plural else '') if mode=='auto' else 'acr'+mode+('pl' if plural else '')) for name,(mode,plural,capital) in ACRO.items() if mode in {'auto','short','long','full'}}
for name in list(SHORTCUTS):
    if name[0].isupper():SHORTCUTS[name]=SHORTCUTS[name][0].upper()+SHORTCUTS[name][1:]
RESETS={'acused','acreset','acresetall','glsreset','glsresetall','glsunset','glsunsetall','glsadd','glsaddall'}
DECLARATIONS={'newacronym','newabbreviation','newglossaryentry','newacro','acrodef','newacroplural','acrodefplural','newacroindefinite','acrodefindefinite','DeclareAcronym'}
CONFIG={'acsetup','setacronymstyle','setabbreviationstyle','glsdisablehyper','glsenablehyper','glssetnoexpandfield'}
FORMS=set(ACRONYM)|set(ACRO)|set(GLS)
TOKEN=re.compile(r'\\(?:'+'|'.join(sorted(FORMS|RESETS,key=len,reverse=True))+r')(?![A-Za-z@])')


def key_values(raw):
    """Balanced literal keys, including acro's hyphens and explicit empty values."""
    result={};pos=0
    while (pos:=skip_space(raw,pos))<len(raw):
        if raw[pos]==',':pos+=1;continue
        m=re.match(r'[A-Za-z][A-Za-z0-9_/-]*',raw[pos:])
        if not m:raise ParseError('Unsupported acronym option syntax')
        key=m[0];pos=skip_space(raw,pos+len(key));value='true'
        if raw[pos:pos+1]=='=':
            pos=skip_space(raw,pos+1);start=pos
            while pos<len(raw) and raw[pos]!=',':
                if raw[pos]=='{':_,pos=group(raw,pos)
                elif raw[pos]=='\\':_,pos=command(raw,pos)
                elif raw[pos]=='}':raise ParseError('Unbalanced acronym option')
                else:pos+=1
            value=raw[start:pos].strip()
            if value.startswith('{'):
                inner,end=group(value,0)
                if end==len(value):value=inner
        if key in result and result[key]!=value:raise ParseError('Conflicting acronym option: '+key)
        result[key]=value
    return result


def declaration_end(name,text,pos):
    if name in {'newacronym','newabbreviation'}:
        pos=options(text,pos)
        for _ in range(3):_,pos=group(text,pos)
    else:
        _,pos=group(text,pos)
        if name in {'DeclareAcronym','newglossaryentry'}:_,pos=group(text,pos)
        elif name.endswith('indefinite'):
            _,pos=group(text,pos);_,pos=group(text,pos)
        else:
            pos=options(text,pos);_,pos=group(text,pos)
    return pos


def literal_key(key,provider):
    # acronym uses csname: ordinary spaces disappear in the control-sequence name.
    # Slashes here are labels, never resource paths. Glossary labels remain strict.
    pattern=r'[A-Za-z0-9 :_.+/*-]+' if provider=='acronym' else r'[A-Za-z0-9:_.+/*-]+'
    if not re.fullmatch(pattern,key) or not key.strip():raise ParseError('Unsupported dynamic acronym key: '+key)
    return key.replace(' ','') if provider=='acronym' else key


def acronym_extra(text,visible):
    out=[];pos=0
    while pos<len(text):
        if text[pos]=='\\':
            name,end=command(text,pos)
            if name=='acroextra':
                value,pos=group(text,end)
                if visible:out.append(value)
            else:out.append(text[pos:end]);pos=end
        else:out.append(text[pos]);pos+=1
    return ''.join(out)


class Definitions:
    def __init__(self):
        self.entries={};self.base_entries={};self.pending={};self.providers={};self.unsafe=[];self.initial_used=set()
        self.settings={'acro':{'first-style':'long-short','subsequent-style':'short'},'glossaries-extra':{'acronym':'short','abbreviation':'long-short'}}

    def provider(self,names,raw):
        for name in names & {'acronym','glossaries','acro','glossaries-extra'}:
            opts=key_values(raw)
            allowed={'acronym':{'nolist','nohyperlinks','printonlyused','printonlyreused','withpage','smaller','error'},
                     'glossaries':{'acronym','acronyms','nonumberlist','nopostdot','notree','nomain','shortcuts','nowarn','nohypertypes','xindy','toc','section','indexonlyfirst','automake','style','nogroupskip','acronymlists'},
                     'acro':set(),'glossaries-extra':{'acronym','abbreviations','automake','nonumberlist','nopostdot','nomain','toc','symbols','nogroupskip','sort','style','shortcuts'}}[name]
            valid=set(opts)<=allowed
            for flag in {'acronym','acronyms','abbreviations','nonumberlist','nolist','printonlyused','printonlyreused','withpage','smaller','nohyperlinks','toc','automake','nomain','nopostdot','notree','nogroupskip','shortcuts'} & opts.keys():
                values={'true','false'}
                if name=='glossaries-extra' and flag=='shortcuts':values={'ac','none'}
                if opts[flag] not in values:valid=False
            previous=self.providers.get(name)
            if previous:
                if any(k not in previous['options'] or previous['options'][k]!=v for k,v in opts.items()):raise ParseError('Conflicting acronym provider reload options: '+name)
                continue # Re-loading without new options never resets a package.
            self.providers[name]=dict(options=opts,valid=valid)

    def style_override(self,name,definition):
        # A known font-only identity wrapper can be normalized without running hooks.
        if definition is not None and definition[:2]==(1,None):
            body=definition[2]
            if re.sub(r'[{}\s]','',normalize(re.sub(r'\\(?:scshape|rmfamily|sffamily|ttfamily|upshape)\b','',body)))=='#1':return
        self.unsafe.append('local style '+name)

    def add(self,provider,key,short,long,extra=None):
        key=literal_key(key,provider)
        if not short.strip() or not long.strip():
            raise ParseError('Unsupported dynamic/empty acronym definition: '+key)
        row=dict(provider=provider,key=key,short=short,long=long,shortplural=short+'s',longplural=long+'s',style='long-short',kind='acronym',type='acronym' if {'acronym','acronyms'} & self.providers.get(provider,{}).get('options',{}).keys() else 'main')
        row.update(extra or {});identity=(provider,key)
        if identity in self.entries:
            if self.base_entries[identity]!=row:raise ParseError('Conflicting acronym definition: '+key)
            return # Exact parsed equivalence, no latest/earliest-wins policy.
        self.base_entries[identity]=dict(row);self.entries[identity]=row
        for field,value in self.pending.pop(identity,{}).items():row[field]=value
        if row.get('shortplural') is None:row['shortplural']=short+'s'

    def glossary_provider(self):
        return 'glossaries-extra' if 'glossaries-extra' in self.providers else 'glossaries'

    def declaration(self,name,text,pos):
        required='acro' if name=='DeclareAcronym' else self.glossary_provider() if name in {'newacronym','newabbreviation','newglossaryentry'} else 'acronym'
        if required not in self.providers:raise ParseError('Unverified acronym declaration provider: '+name)
        if name in {'newacronym','newabbreviation','newglossaryentry','DeclareAcronym'}:
            start=skip_space(text,pos);settings=''
            if name in {'newacronym','newabbreviation'} and text[start:start+1]=='[':settings,start=group(text,start,'[',']')
            key,start=group(text,start)
            if name in {'newacronym','newabbreviation'}:
                short,start=group(text,start);long,end=group(text,start);props=key_values(settings)
                allowed={'shortplural','longplural','type','sort','description','descriptionplural','plural','first','firstplural','category'}
                unknown=set(props)-allowed
                if unknown:raise ParseError('Unsupported newacronym option: '+','.join(sorted(unknown)))
                extra=dict(props);extra['metadata']=dict(props)
                provider=self.glossary_provider()
                if name=='newabbreviation' and provider!='glossaries-extra':raise ParseError('newabbreviation requires glossaries-extra')
                if provider=='glossaries-extra':
                    category=props.get('category','acronym' if name=='newacronym' else 'abbreviation')
                    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*',category):raise ParseError('Dynamic abbreviation category')
                    extra.update(category=category,style=self.settings[provider].get(category,self.settings[provider]['abbreviation']))
                elif 'category' in props:raise ParseError('Glossary category requires glossaries-extra')
                self.add(provider,key,short,long,extra);return end
            properties,end=group(text,start);props=key_values(properties)
            if name=='DeclareAcronym':
                allowed={'short','long','short-plural','long-plural','short-plural-form','long-plural-form','tag','class','cite','sort','first-style','short-format','long-format','format'}
                if set(props)-allowed:raise ParseError('Unsupported acro properties: '+','.join(sorted(set(props)-allowed)))
                short=props.get('short','');long=props.get('long','')
                extra=dict(shortplural=props.get('short-plural-form',short+props.get('short-plural','s')),
                           longplural=props.get('long-plural-form',long+props.get('long-plural','s')),
                           style=props.get('first-style',self.settings['acro']['first-style']),metadata=props)
                for field in ('format','short-format','long-format'):
                    if field in props and props[field].strip() not in {r'\textit',r'\textbf',r'\textsc',r'\emph',r'\itshape',r'\bfseries',r'\scshape'}:
                        raise ParseError('Unsupported acro format hook: '+props[field])
                self.add('acro',key,short,long,extra);return end
            allowed={'name','description','text','plural','first','firstplural','type','sort','symbol'}
            if set(props)-allowed:raise ParseError('Unsupported glossary entry properties: '+','.join(sorted(set(props)-allowed)))
            short=props.get('text',props.get('name',''));first=props.get('first',short)
            if 'first' in props and 'firstplural' not in props:raise ParseError('Explicit glossary first needs verified firstplural: '+key)
            extra=dict(kind='glossary',shortplural=props.get('plural',short+'s'),longplural=props.get('firstplural',props.get('plural',short+'s')),type=props.get('type','main'),metadata=props)
            self.add(self.glossary_provider(),key,short,first,extra);return end
        return self.acronym_declaration(name,text,pos)

    def newacronym(self,text,pos):return self.declaration('newacronym',text,pos)

    def acronym_declaration(self,name,body,cursor):
        key,cursor=group(body,cursor)
        if name in {'acro','acrodef','newacro'}:
            short=key;cursor=skip_space(body,cursor)
            if body[cursor:cursor+1]=='[':short,cursor=group(body,cursor,'[',']')
            long,cursor=group(body,cursor);self.add('acronym',key,short,acronym_extra(long,False),dict(list_long=acronym_extra(long,True)))
        elif name in {'acroplural','acrodefplural','newacroplural','acrodefindefinite','newacroindefinite'}:
            identity=('acronym',literal_key(key,'acronym'))
            row=self.entries.get(identity)
            if row is None:row=self.pending.setdefault(identity,{})
            if name.endswith('plural'):
                cursor=skip_space(body,cursor);short=row.get('short','')+'s' if 'short' in row else None
                if body[cursor:cursor+1]=='[':short,cursor=group(body,cursor,'[',']')
                long,cursor=group(body,cursor)
                if 'plural_declared' in row and (row['shortplural'],row['longplural'])!=(short,long):raise ParseError('Conflicting acronym plural: '+key)
                row.update(shortplural=short,longplural=long,plural_declared=True)
            else:
                short,cursor=group(body,cursor);long,cursor=group(body,cursor)
                if 'indefinite' in row and row['indefinite']!=(short,long):raise ParseError('Conflicting acronym indefinite: '+key)
                row['indefinite']=(short,long)
        else:raise ParseError('Unsupported acronym declaration: '+name)
        return cursor

    def acronym_list(self,text,pos,loader=None):
        start=options(text,pos);body,end=environment(text,start,'acronym');cursor=0;items=[]
        if loader:body=loader(body)
        while (cursor:=skip_space(body,cursor))<len(body):
            name,cursor=command(body,cursor);label_pos=cursor
            if name=='itemsep':
                m=re.match(r'\s*=?\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|em|ex)\b',body[cursor:])
                if not m:raise ParseError('Dynamic acronym list itemsep')
                cursor+=len(m[0]);continue
            cursor=self.acronym_declaration(name,body,cursor)
            if name=='acro':
                key,_=group(body,label_pos);row=self.entries['acronym',literal_key(key,'acronym')]
                items.append((row['short'],row.get('list_long',row['long'])))
        return end,items

    def configure(self,name,text,end):
        required='acro' if name=='acsetup' else self.glossary_provider()
        if required not in self.providers:raise ParseError('Unverified acronym configuration provider: '+name)
        if name in {'glsdisablehyper','glsenablehyper'}:return end
        if name=='setabbreviationstyle':
            if 'glossaries-extra' not in self.providers:raise ParseError('Abbreviation style requires glossaries-extra')
            cursor=skip_space(text,end);category='abbreviation'
            if text[cursor:cursor+1]=='[':category,cursor=group(text,cursor,'[',']')
            value,after=group(text,cursor)
            if value not in {'short','long','long-short','short-long'}:raise ParseError('Unsupported abbreviation style: '+value)
            if any(p=='glossaries-extra' and row.get('category')==category and row['style']!=value for (p,k),row in self.entries.items()):raise ParseError('Abbreviation style changed after definition')
            self.settings['glossaries-extra'][category]=value;return after
        value,after=group(text,end)
        if name=='glssetnoexpandfield':
            if value not in {'short','long','shortplural','longplural','description','descriptionplural','first','text','plural','firstplural'}:raise ParseError('Unsupported glossary field expansion setting: '+value)
        elif name=='setacronymstyle':
            if 'glossaries-extra' in self.providers:raise ParseError('setacronymstyle is not the glossaries-extra API')
            if value not in {'long-short','long-sc-short'}:raise ParseError('Unsupported glossary style: '+value)
        elif name=='acsetup':
            settings=key_values(value)
            if set(settings)-{'first-style','subsequent-style'}:raise ParseError('Unsupported acro setup: '+','.join(sorted(settings)))
            if any(v not in {'long-short','short-long','short','long'} for v in settings.values()):raise ParseError('Unsupported acro display template')
            self.settings['acro'].update(settings)
        return after


class Usage:
    def __init__(self,gatherer):
        import copy
        self.gatherer=gatherer;self.defs=copy.deepcopy(gatherer.acronyms);self.used=set(self.defs.initial_used);self.count=0

    def route(self,name):
        providers=self.defs.providers
        if name in GLS or name.startswith('gls'):
            p=self.defs.glossary_provider()
            return (p,name) if p in providers else (None,name)
        candidates=[p for p in ('acronym','acro') if p in providers]
        for p in ('glossaries','glossaries-extra'):
            if p in providers and self.defs.providers[p]['options'].get('shortcuts')==('ac' if p=='glossaries-extra' else 'true'):candidates.append(p)
        if len(candidates)>1:raise ParseError('Ambiguous acronym command provider: '+name)
        p=candidates[0] if candidates else None
        return p,SHORTCUTS.get(name,name) if p and p.startswith('glossaries') else name

    def expand_literal(self,value,chain=()):
        if len(chain)>16:raise ParseError('Acronym literal expansion depth')
        out=[];pos=0
        while pos<len(value):
            if value[pos]=='\\':
                name,end=command(value,pos)
                if name in self.gatherer.macros:
                    history=self.gatherer.caption_macro_declarations.get(name,[]);argc,default,body=self.gatherer.macros[name]
                    if len(history)!=1 or not history[0]['global_preamble'] or argc!=0 or default is not None or name in chain:
                        raise ParseError('Unverified/scoped/source macro in acronym form: '+name)
                    out.append(self.expand_literal(body,(*chain,name)));pos=end;continue
                if name in {'MakeLowercase','MakeUppercase'}:
                    literal,stop=group(value,end)
                    if not re.fullmatch(r'[A-Za-z0-9 .,;:!?+/-]+',literal):raise ParseError('Nonliteral acronym case conversion')
                    out.append(literal.lower() if name=='MakeLowercase' else literal.upper());pos=stop;continue
                out.append(value[pos:end]);pos=end
            else:out.append(value[pos]);pos+=1
        return ''.join(out)

    def replace(self,name,text,end,*,in_float=False):
        if name not in FORMS|RESETS|DECLARATIONS|CONFIG:return None
        history=self.gatherer.caption_macro_declarations.get(name,[])
        if history and (len(history)!=1 or not history[0]['global_preamble']
                        or history[0]['definition']!=self.gatherer.macros.get(name)
                        or history[0]['kind'] in {'let','futurelet','providecommand'}):
            raise ParseError('Scoped/redefined/aliased acronym command requires execution semantics: '+name)
        if name in self.gatherer.macros:return None
        if name in DECLARATIONS:
            if name=='DeclareAcronym' and 'acro' not in self.defs.providers:return None
            if name.startswith('newgloss') or name in {'newacronym','newabbreviation'}:
                if not any(p.startswith('glossaries') for p in self.defs.providers):return None
            elif name!='DeclareAcronym' and 'acronym' not in self.defs.providers:return None
            return '',self.defs.declaration(name,text,end)
        if name in CONFIG:return '',self.defs.configure(name,text,end)
        provider,form=self.route(name)
        if provider is None:return None
        if not self.defs.providers[provider]['valid'] or self.defs.unsafe:
            raise ParseError('Unsupported acronym provider options/style/scope: '+provider)
        if name in RESETS:
            supported={'acused','acresetall'} if provider=='acronym' else {'acreset','acresetall'} if provider=='acro' else {n for n in RESETS if n.startswith('gls')}
            if name not in supported:raise ParseError('Unsupported state command for '+provider+': '+name)
            if text[skip_space(text,end):skip_space(text,end)+1] in {'*','+'}:raise ParseError('Unsupported acronym state modifier: '+name)
            if name=='acreset' and provider=='acronym':raise ParseError('acronym provider has acresetall, not acreset')
            if name=='acused' and provider!='acronym':raise ParseError('acused requires acronym provider')
            selected=None
            if name.endswith('all'):
                cursor=skip_space(text,end)
                if text[cursor:cursor+1]=='[':
                    if not provider.startswith('glossaries'):raise ParseError('Unsupported acronym reset options')
                    types,end=group(text,cursor,'[',']');selected={t.strip() for t in types.split(',')}
                    if not all(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*',t) for t in selected):raise ParseError('Dynamic glossary type filter')
                keys={k for k,row in self.defs.entries.items() if k[0]==provider and (selected is None or row['type'] in selected)}
            else:
                key,end=group(text,end);identity=(provider,literal_key(key,provider))
                if identity not in self.defs.entries:raise ParseError('Unresolved acronym state key: '+key)
                keys={identity}
            if name.startswith('glsadd'):return '',end # index-only; does not change first-use flags
            if name in {'acused','glsunset','glsunsetall'}:self.used.update(keys)
            else:self.used.difference_update(keys)
            return '',end
        table=ACRONYM if provider=='acronym' else ACRO if provider=='acro' else GLS
        if form not in table:return None
        if form.lower().startswith('glsfmt') and provider!='glossaries-extra':return None
        mode,plural,capital=table[form];cursor=skip_space(text,end);star=False
        if text[cursor:cursor+1] in {'*','+'}:
            star=text[cursor]=='*'
            if text[cursor]=='+' and not provider.startswith('glossaries'):raise ParseError('Unsupported acronym plus modifier')
            if form.lower().startswith('glsentry'):raise ParseError('Glossary entry accessor has no star modifier')
            cursor+=1
        cursor=skip_space(text,cursor);settings={}
        if text[cursor:cursor+1]=='[':
            value,cursor=group(text,cursor,'[',']')
            if provider=='acronym':
                if mode not in {'auto','full'} or not re.fullmatch(r'[0-4]',value.strip()):raise ParseError('Unsupported acronym linebreak penalty')
            else:
                settings=key_values(value)
                if provider=='acro':
                    if set(settings)-{'first-style'} or any(v not in {'long-short','short-long','short','long'} for v in settings.values()):raise ParseError('Unsupported acro usage option')
                elif set(settings)-{'hyper','noindex','counter','format','local'} or settings.get('local','false')!='false':raise ParseError('Unsupported glossary usage option/scope')
                elif any(settings[k] not in {'true','false'} for k in ('hyper','noindex') if k in settings):raise ParseError('Nonliteral glossary link/index flag')
        key,after=group(text,cursor)
        key=literal_key(key,provider)
        identity=(provider,key);row=self.defs.entries.get(identity)
        if row is None:raise ParseError('Unresolved acronym definition: '+provider+':'+key)
        insert=''
        if provider.startswith('glossaries') and not form.lower().startswith('glsentry'):
            cursor=skip_space(text,after)
            if text[cursor:cursor+1]=='[':insert,after=group(text,cursor,'[',']');validate_form(insert)
        self.count+=1
        if self.count>10000:raise ParseError('Acronym expansion limit')
        short=self.expand_literal(row['shortplural' if plural else 'short']);long=self.expand_literal(row['longplural' if plural else 'long'])
        for value in (short,long):
            if active_forms(value) or re.search(r'\\(?:if[A-Za-z]*|else|fi|def|let|input|include|newcommand)\b|(?<!\\)#',value):raise ParseError('Dynamic/recursive acronym form: '+key)
            validate_form(value)
        first=identity not in self.used;kind=mode
        if mode=='auto':kind='full' if first else 'short'
        if mode in {'short_used','long_used'}:kind=mode.split('_')[0]
        style=settings.get('first-style',row['style'])
        if provider=='acro' and mode=='auto' and not first:
            style=self.defs.settings['acro']['subsequent-style'];kind='full'
        if kind=='full' and row['kind']=='glossary':result=long+insert
        elif kind=='full':
            if style=='long-short':result=long+insert+' ('+short+')'
            elif style=='short-long':result=short+' ('+long+insert+')'
            elif style=='short':result=short+insert
            elif style=='long':result=long+insert
            else:raise ParseError('Unsupported acronym display style: '+style)
        else:result=(short if kind=='short' else long)+insert
        if capital and not (provider=='acronym' and kind=='short'):
            if not re.match(r'[A-Za-z]',result):raise ParseError('Nonliteral glossary capitalization: '+key)
            result=result[0].upper()+result[1:]
        if provider=='acro' and (first or mode=='full') and not star and not in_float and row.get('metadata',{}).get('cite'):
            cite=row['metadata']['cite'];citation=r'\cite'+(cite if cite.startswith(('[','{')) else '{'+cite+'}')
            from .latex import citation_keys
            citation_keys(citation);result+='~'+citation
        mark=(provider=='acro' and not star and not in_float or provider=='acronym' and not star and mode in {'auto','full','short_used','long_used'} or provider.startswith('glossaries') and form.lower().startswith('gls') and not form.lower().startswith(('glsentry','glsfmt')))
        if mark:self.used.add(identity)
        return result,after

    def raw(self,text,depth=0,*,in_float=False):
        """Known visible leaf contexts; opaque IDs and literals never use entries."""
        lexical=mask_root_inline_verbatim(mask_literals(text))
        referenced={name for name in re.findall(r'\\([A-Za-z@]+)',lexical)}
        source_alias=any(name in self.gatherer.macros and active_forms(self.gatherer.macros[name][2]) for name in referenced)
        if not (active_forms(text) or source_alias) or not (self.defs.entries or self.defs.providers):return text
        if depth>40:raise ParseError('Acronym leaf recursion limit')
        out=[];pos=0
        visible={'caption','textbf','textit','emph','textrm','textsf','texttt','textsc','textnormal','textup','textsl','underline','mbox','hbox','fbox','footnote','footnotetext','thanks','textsuperscript','textsubscript'}
        opaque={'label','ref','eqref','autoref','cref','Cref','url','path','includegraphics','bibliography','bibliographystyle','nocite'}
        while pos<len(text):
            if text[pos]=='$' or text.startswith((r'\(',r'\['),pos):
                token='$$' if text.startswith('$$',pos) else '$' if text[pos]=='$' else text[pos:pos+2]
                closing={'$':'$','$$':'$$',r'\(':r'\)',r'\[':r'\]'}[token]
                stop=text.find(closing,pos+len(token))
                if stop<0:raise ParseError('Unclosed acronym-context math')
                end=stop+len(closing);raw=text[pos:end]
                if active_forms(raw):raise ParseError('Acronym in math requires explicit provider semantics')
                out.append(raw);pos=end;continue
            if text[pos]=='{':
                value,end=group(text,pos);out.append('{'+self.raw(value,depth+1,in_float=in_float)+'}');pos=end;continue
            if text[pos]!='\\':out.append(text[pos]);pos+=1;continue
            name,end=command(text,pos)
            if name=='verb':
                start=end+int(text[end:end+1]=='*');delimiter=text[start:start+1];stop=text.find(delimiter,start+1) if delimiter else -1
                if stop<0:raise ParseError('Unclosed inline verbatim')
                end=stop+1;out.append(text[pos:end])
            elif name in FORMS|RESETS:
                value=self.replace(name,text,end,in_float=in_float)
                if value is None:raise ParseError('Unresolved/source-overridden acronym in raw leaf: '+name)
                replacement,end=value;out.append(replacement)
            elif name=='begin':
                env,end=group(text,end)
                if env in self.gatherer.local_environments or {env,'end'+env} & self.gatherer.macros.keys():
                    raw,stop=environment(text,end,env)
                    if active_forms(raw):raise ParseError('Local acronym leaf environment requires execution semantics: '+env)
                    out.append(text[pos:stop]);pos=stop;continue
                if env in {'figure','figure*','table','table*'} or env in {'subfigure','subtable'} and bool(self.gatherer.packages & {'subcaption','subfig'}) or env=='wrapfigure' and 'wrapfig' in self.gatherer.packages:
                    body,stop=environment(text,end,env)
                    closing=text[end+len(body):stop]
                    out.append(text[pos:end]+self.raw(body,depth+1,in_float=True)+closing)
                    pos=stop;continue
                if env in {'verbatim','verbatim*','lstlisting','thebibliography','comment'}:
                    _,end=environment(text,end,env)
                elif env not in {'figure','figure*','table','table*','tabular','tabular*','center','flushleft','flushright','minipage'} and not (env=='tabularx' and 'tabularx' in self.gatherer.packages or env=='threeparttable' and 'threeparttable' in self.gatherer.packages or env=='adjustbox' and 'adjustbox' in self.gatherer.packages):
                    raw,stop=environment(text,end,env)
                    if active_forms(raw):raise ParseError('Opaque acronym environment requires execution semantics: '+env)
                    end=stop
                out.append(text[pos:end])
            elif name in opaque or re.fullmatch(r'[cC]ite[A-Za-z]*|onlinecite',name):
                end+=int(text[end:end+1]=='*');end=options(text,options(text,end))
                while text[skip_space(text,end):skip_space(text,end)+1]=='{':_,end=group(text,end)
                out.append(text[pos:end])
            elif name=='href':
                _,start=group(text,end);body,end=group(text,start)
                out.append(text[pos:start]+'{'+self.raw(body,depth+1,in_float=in_float)+'}')
            elif name in {'resizebox','scalebox','multicolumn','captionof'} and name not in self.gatherer.macros:
                permitted=(name=='multicolumn' or name in {'resizebox','scalebox'} and 'graphicx' in self.gatherer.packages or name=='captionof' and bool(self.gatherer.packages & {'caption','capt-of','acmart'}))
                if not permitted:raise ParseError('Unverified acronym leaf wrapper provider: '+name)
                cursor=end+int(text[end:end+1]=='*')
                count=2 if name in {'resizebox','multicolumn'} else 1
                for _ in range(count):
                    arg,cursor=group(text,cursor)
                    if active_forms(arg):raise ParseError('Acronym in layout argument requires TeX semantics')
                if name=='scalebox':cursor=options(text,cursor)
                body,stop=group(text,cursor)
                out.append(text[pos:skip_space(text,cursor)]+'{'+self.raw(body,depth+1,in_float=in_float)+'}');end=stop
            elif name in self.gatherer.macros:
                history=self.gatherer.caption_macro_declarations.get(name,[])
                definition=self.gatherer.macros[name]
                proved=(history and all(h['global_preamble'] and h['kind'] in {'newcommand','renewcommand','def','DeclareRobustCommand'} and h['ordinal']<self.gatherer.caption_first_uses.get(name,-1) for h in history) and history[-1]['definition']==definition)
                replacement=definition[2].strip()
                transparent=(replacement=='#1' or re.fullmatch(r'\{?\s*\\color\{[A-Za-z]+\}\s*#1\s*\}?',replacement) and 'color' not in self.gatherer.macros and bool(self.gatherer.packages & {'color','xcolor'}))
                tokens=set(re.findall(r'\\([A-Za-z@]+)',replacement))
                literal_commands=FORMS|RESETS|{'textbf','textit','emph','textrm','textsf','texttt','textsc','textnormal','textup','textsl'}
                if 'xspace' in self.gatherer.packages:literal_commands.add('xspace')
                if proved and definition[:2]==(0,None) and tokens<=literal_commands and not tokens & self.gatherer.macros.keys() and '#' not in replacement:
                    out.append(self.raw(replacement,depth+1,in_float=in_float))
                elif proved and definition[:2]==(1,None) and (not replacement or transparent):
                    body,end=group(text,end)
                    # Empty replacement never executes its argument (and never marks a key used).
                    out.append(self.raw(replacement.replace('#1',body),depth+1,in_float=in_float))
                else:
                    cursor=options(text,end)
                    while text[skip_space(text,cursor):skip_space(text,cursor)+1]=='{':_,cursor=group(text,cursor)
                    if active_forms(text[end:cursor]) or active_forms(replacement):raise ParseError('Opaque acronym context requires execution semantics: '+name)
                    out.append(text[pos:cursor]);end=cursor
            elif name in visible and name not in self.gatherer.macros:
                start=end+int(text[end:end+1]=='*');cursor=options(text,start)
                if active_forms(text[start:cursor]):raise ParseError('Acronym in optional/moving argument requires TeX semantics')
                body,end=group(text,cursor);out.append(text[pos:skip_space(text,cursor)]+'{'+self.raw(body,depth+1,in_float=in_float)+'}')
            else:
                # Unknown command arguments are not assumed to be executed text.
                cursor=options(text,end)
                while text[skip_space(text,cursor):skip_space(text,cursor)+1]=='{':_,cursor=group(text,cursor)
                if active_forms(text[end:cursor]) or (name in self.gatherer.macros and active_forms(self.gatherer.macros[name][2])):
                    raise ParseError('Opaque acronym context requires execution semantics: '+name)
                out.append(text[pos:cursor]);end=cursor
            pos=end
        return ''.join(out)
