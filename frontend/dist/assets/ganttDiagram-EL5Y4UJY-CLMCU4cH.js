import{g as fe,s as he,n as ke,m as me,a as ye,b as ge,_ as l,c as at,d as pe,l as it,j as ve,K as Te,o as xe,v as be}from"./mermaid.core-CPyCSlwp.js";import{d as R,a as we,b as _e,c as Ce,e as De}from"./vendor-element-plus-DQH8KQoj.js";import{s as mt}from"./d3-selection-D5hwjrp8.js";import{t as Se,m as Ee,a as Ie,l as Ae,c as jt,d as Xt,e as Fe,f as Le,g as Me,h as Oe,i as Ve,j as Re,k as We,n as Ht,p as Ut,q as Gt,s as Kt,r as Jt}from"./d3-scale-C2elMTT3.js";import{h as Pe}from"./d3-interpolate-7N3Rrv4i.js";import"./index-BECM-55v.js";import"./vendor-vue-2DXoPQ5X.js";function Ne(t){return t}var gt=1,Ct=2,St=3,yt=4,Qt=1e-6;function Ye(t){return"translate("+t+",0)"}function ze(t){return"translate(0,"+t+")"}function Be(t){return e=>+t(e)}function qe(t,e){return e=Math.max(0,t.bandwidth()-e*2)/2,t.round()&&(e=Math.round(e)),r=>+t(r)+e}function je(){return!this.__axis}function ee(t,e){var r=[],n=null,s=null,h=6,m=6,S=3,E=typeof window<"u"&&window.devicePixelRatio>1?0:.5,O=t===gt||t===yt?-1:1,I=t===yt||t===Ct?"x":"y",P=t===gt||t===St?Ye:ze;function _(p){var X=n??(e.ticks?e.ticks.apply(e,r):e.domain()),N=s??(e.tickFormat?e.tickFormat.apply(e,r):Ne),D=Math.max(h,0)+S,Q=e.range(),H=+Q[0]+E,U=+Q[Q.length-1]+E,G=(e.bandwidth?qe:Be)(e.copy(),E),B=p.selection?p.selection():p,q=B.selectAll(".domain").data([null]),W=B.selectAll(".tick").data(X,e).order(),Z=W.exit(),K=W.enter().append("g").attr("class","tick"),k=W.select("line"),v=W.select("text");q=q.merge(q.enter().insert("path",".tick").attr("class","domain").attr("stroke","currentColor")),W=W.merge(K),k=k.merge(K.append("line").attr("stroke","currentColor").attr(I+"2",O*h)),v=v.merge(K.append("text").attr("fill","currentColor").attr(I,O*D).attr("dy",t===gt?"0em":t===St?"0.71em":"0.32em")),p!==B&&(q=q.transition(p),W=W.transition(p),k=k.transition(p),v=v.transition(p),Z=Z.transition(p).attr("opacity",Qt).attr("transform",function(g){return isFinite(g=G(g))?P(g+E):this.getAttribute("transform")}),K.attr("opacity",Qt).attr("transform",function(g){var y=this.parentNode.__axis;return P((y&&isFinite(y=y(g))?y:G(g))+E)})),Z.remove(),q.attr("d",t===yt||t===Ct?m?"M"+O*m+","+H+"H"+E+"V"+U+"H"+O*m:"M"+E+","+H+"V"+U:m?"M"+H+","+O*m+"V"+E+"H"+U+"V"+O*m:"M"+H+","+E+"H"+U),W.attr("opacity",1).attr("transform",function(g){return P(G(g)+E)}),k.attr(I+"2",O*h),v.attr(I,O*D).text(N),B.filter(je).attr("fill","none").attr("font-size",10).attr("font-family","sans-serif").attr("text-anchor",t===Ct?"start":t===yt?"end":"middle"),B.each(function(){this.__axis=G})}return _.scale=function(p){return arguments.length?(e=p,_):e},_.ticks=function(){return r=Array.from(arguments),_},_.tickArguments=function(p){return arguments.length?(r=p==null?[]:Array.from(p),_):r.slice()},_.tickValues=function(p){return arguments.length?(n=p==null?null:Array.from(p),_):n&&n.slice()},_.tickFormat=function(p){return arguments.length?(s=p,_):s},_.tickSize=function(p){return arguments.length?(h=m=+p,_):h},_.tickSizeInner=function(p){return arguments.length?(h=+p,_):h},_.tickSizeOuter=function(p){return arguments.length?(m=+p,_):m},_.tickPadding=function(p){return arguments.length?(S=+p,_):S},_.offset=function(p){return arguments.length?(E=+p,_):E},_}function Xe(t){return ee(gt,t)}function He(t){return ee(St,t)}var Et=(function(){var t=l(function(y,a,d,f){for(d=d||{},f=y.length;f--;d[y[f]]=a);return d},"o"),e=[6,8,10,12,13,14,15,16,17,18,20,21,22,23,24,25,26,27,28,29,30,31,33,35,36,38,40],r=[1,26],n=[1,27],s=[1,28],h=[1,29],m=[1,30],S=[1,31],E=[1,32],O=[1,33],I=[1,34],P=[1,9],_=[1,10],p=[1,11],X=[1,12],N=[1,13],D=[1,14],Q=[1,15],H=[1,16],U=[1,19],G=[1,20],B=[1,21],q=[1,22],W=[1,23],Z=[1,25],K=[1,35],k={trace:l(function(){},"trace"),yy:{},symbols_:{error:2,start:3,gantt:4,document:5,EOF:6,line:7,SPACE:8,statement:9,NL:10,weekday:11,weekday_monday:12,weekday_tuesday:13,weekday_wednesday:14,weekday_thursday:15,weekday_friday:16,weekday_saturday:17,weekday_sunday:18,weekend:19,weekend_friday:20,weekend_saturday:21,dateFormat:22,inclusiveEndDates:23,topAxis:24,axisFormat:25,tickInterval:26,excludes:27,includes:28,todayMarker:29,title:30,acc_title:31,acc_title_value:32,acc_descr:33,acc_descr_value:34,acc_descr_multiline_value:35,section:36,clickStatement:37,taskTxt:38,taskData:39,click:40,callbackname:41,callbackargs:42,href:43,clickStatementDebug:44,$accept:0,$end:1},terminals_:{2:"error",4:"gantt",6:"EOF",8:"SPACE",10:"NL",12:"weekday_monday",13:"weekday_tuesday",14:"weekday_wednesday",15:"weekday_thursday",16:"weekday_friday",17:"weekday_saturday",18:"weekday_sunday",20:"weekend_friday",21:"weekend_saturday",22:"dateFormat",23:"inclusiveEndDates",24:"topAxis",25:"axisFormat",26:"tickInterval",27:"excludes",28:"includes",29:"todayMarker",30:"title",31:"acc_title",32:"acc_title_value",33:"acc_descr",34:"acc_descr_value",35:"acc_descr_multiline_value",36:"section",38:"taskTxt",39:"taskData",40:"click",41:"callbackname",42:"callbackargs",43:"href"},productions_:[0,[3,3],[5,0],[5,2],[7,2],[7,1],[7,1],[7,1],[11,1],[11,1],[11,1],[11,1],[11,1],[11,1],[11,1],[19,1],[19,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,1],[9,2],[9,2],[9,1],[9,1],[9,1],[9,2],[37,2],[37,3],[37,3],[37,4],[37,3],[37,4],[37,2],[44,2],[44,3],[44,3],[44,4],[44,3],[44,4],[44,2]],performAction:l(function(a,d,f,u,C,i,w){var c=i.length-1;switch(C){case 1:return i[c-1];case 2:this.$=[];break;case 3:i[c-1].push(i[c]),this.$=i[c-1];break;case 4:case 5:this.$=i[c];break;case 6:case 7:this.$=[];break;case 8:u.setWeekday("monday");break;case 9:u.setWeekday("tuesday");break;case 10:u.setWeekday("wednesday");break;case 11:u.setWeekday("thursday");break;case 12:u.setWeekday("friday");break;case 13:u.setWeekday("saturday");break;case 14:u.setWeekday("sunday");break;case 15:u.setWeekend("friday");break;case 16:u.setWeekend("saturday");break;case 17:u.setDateFormat(i[c].substr(11)),this.$=i[c].substr(11);break;case 18:u.enableInclusiveEndDates(),this.$=i[c].substr(18);break;case 19:u.TopAxis(),this.$=i[c].substr(8);break;case 20:u.setAxisFormat(i[c].substr(11)),this.$=i[c].substr(11);break;case 21:u.setTickInterval(i[c].substr(13)),this.$=i[c].substr(13);break;case 22:u.setExcludes(i[c].substr(9)),this.$=i[c].substr(9);break;case 23:u.setIncludes(i[c].substr(9)),this.$=i[c].substr(9);break;case 24:u.setTodayMarker(i[c].substr(12)),this.$=i[c].substr(12);break;case 27:u.setDiagramTitle(i[c].substr(6)),this.$=i[c].substr(6);break;case 28:this.$=i[c].trim(),u.setAccTitle(this.$);break;case 29:case 30:this.$=i[c].trim(),u.setAccDescription(this.$);break;case 31:u.addSection(i[c].substr(8)),this.$=i[c].substr(8);break;case 33:u.addTask(i[c-1],i[c]),this.$="task";break;case 34:this.$=i[c-1],u.setClickEvent(i[c-1],i[c],null);break;case 35:this.$=i[c-2],u.setClickEvent(i[c-2],i[c-1],i[c]);break;case 36:this.$=i[c-2],u.setClickEvent(i[c-2],i[c-1],null),u.setLink(i[c-2],i[c]);break;case 37:this.$=i[c-3],u.setClickEvent(i[c-3],i[c-2],i[c-1]),u.setLink(i[c-3],i[c]);break;case 38:this.$=i[c-2],u.setClickEvent(i[c-2],i[c],null),u.setLink(i[c-2],i[c-1]);break;case 39:this.$=i[c-3],u.setClickEvent(i[c-3],i[c-1],i[c]),u.setLink(i[c-3],i[c-2]);break;case 40:this.$=i[c-1],u.setLink(i[c-1],i[c]);break;case 41:case 47:this.$=i[c-1]+" "+i[c];break;case 42:case 43:case 45:this.$=i[c-2]+" "+i[c-1]+" "+i[c];break;case 44:case 46:this.$=i[c-3]+" "+i[c-2]+" "+i[c-1]+" "+i[c];break}},"anonymous"),table:[{3:1,4:[1,2]},{1:[3]},t(e,[2,2],{5:3}),{6:[1,4],7:5,8:[1,6],9:7,10:[1,8],11:17,12:r,13:n,14:s,15:h,16:m,17:S,18:E,19:18,20:O,21:I,22:P,23:_,24:p,25:X,26:N,27:D,28:Q,29:H,30:U,31:G,33:B,35:q,36:W,37:24,38:Z,40:K},t(e,[2,7],{1:[2,1]}),t(e,[2,3]),{9:36,11:17,12:r,13:n,14:s,15:h,16:m,17:S,18:E,19:18,20:O,21:I,22:P,23:_,24:p,25:X,26:N,27:D,28:Q,29:H,30:U,31:G,33:B,35:q,36:W,37:24,38:Z,40:K},t(e,[2,5]),t(e,[2,6]),t(e,[2,17]),t(e,[2,18]),t(e,[2,19]),t(e,[2,20]),t(e,[2,21]),t(e,[2,22]),t(e,[2,23]),t(e,[2,24]),t(e,[2,25]),t(e,[2,26]),t(e,[2,27]),{32:[1,37]},{34:[1,38]},t(e,[2,30]),t(e,[2,31]),t(e,[2,32]),{39:[1,39]},t(e,[2,8]),t(e,[2,9]),t(e,[2,10]),t(e,[2,11]),t(e,[2,12]),t(e,[2,13]),t(e,[2,14]),t(e,[2,15]),t(e,[2,16]),{41:[1,40],43:[1,41]},t(e,[2,4]),t(e,[2,28]),t(e,[2,29]),t(e,[2,33]),t(e,[2,34],{42:[1,42],43:[1,43]}),t(e,[2,40],{41:[1,44]}),t(e,[2,35],{43:[1,45]}),t(e,[2,36]),t(e,[2,38],{42:[1,46]}),t(e,[2,37]),t(e,[2,39])],defaultActions:{},parseError:l(function(a,d){if(d.recoverable)this.trace(a);else{var f=new Error(a);throw f.hash=d,f}},"parseError"),parse:l(function(a){var d=this,f=[0],u=[],C=[null],i=[],w=this.table,c="",V=0,o=0,T=2,x=1,A=i.slice.call(arguments,1),b=Object.create(this.lexer),L={yy:{}};for(var F in this.yy)Object.prototype.hasOwnProperty.call(this.yy,F)&&(L.yy[F]=this.yy[F]);b.setInput(a,L.yy),L.yy.lexer=b,L.yy.parser=this,typeof b.yylloc>"u"&&(b.yylloc={});var dt=b.yylloc;i.push(dt);var bt=b.options&&b.options.ranges;typeof L.yy.parseError=="function"?this.parseError=L.yy.parseError:this.parseError=Object.getPrototypeOf(this).parseError;function de(z){f.length=f.length-2*z,C.length=C.length-z,i.length=i.length-z}l(de,"popStack");function Bt(){var z;return z=u.pop()||b.lex()||x,typeof z!="number"&&(z instanceof Array&&(u=z,z=u.pop()),z=d.symbols_[z]||z),z}l(Bt,"lex");for(var Y,et,j,wt,nt={},ht,$,qt,kt;;){if(et=f[f.length-1],this.defaultActions[et]?j=this.defaultActions[et]:((Y===null||typeof Y>"u")&&(Y=Bt()),j=w[et]&&w[et][Y]),typeof j>"u"||!j.length||!j[0]){var _t="";kt=[];for(ht in w[et])this.terminals_[ht]&&ht>T&&kt.push("'"+this.terminals_[ht]+"'");b.showPosition?_t="Parse error on line "+(V+1)+`:
`+b.showPosition()+`
Expecting `+kt.join(", ")+", got '"+(this.terminals_[Y]||Y)+"'":_t="Parse error on line "+(V+1)+": Unexpected "+(Y==x?"end of input":"'"+(this.terminals_[Y]||Y)+"'"),this.parseError(_t,{text:b.match,token:this.terminals_[Y]||Y,line:b.yylineno,loc:dt,expected:kt})}if(j[0]instanceof Array&&j.length>1)throw new Error("Parse Error: multiple actions possible at state: "+et+", token: "+Y);switch(j[0]){case 1:f.push(Y),C.push(b.yytext),i.push(b.yylloc),f.push(j[1]),Y=null,o=b.yyleng,c=b.yytext,V=b.yylineno,dt=b.yylloc;break;case 2:if($=this.productions_[j[1]][1],nt.$=C[C.length-$],nt._$={first_line:i[i.length-($||1)].first_line,last_line:i[i.length-1].last_line,first_column:i[i.length-($||1)].first_column,last_column:i[i.length-1].last_column},bt&&(nt._$.range=[i[i.length-($||1)].range[0],i[i.length-1].range[1]]),wt=this.performAction.apply(nt,[c,o,V,L.yy,j[1],C,i].concat(A)),typeof wt<"u")return wt;$&&(f=f.slice(0,-1*$*2),C=C.slice(0,-1*$),i=i.slice(0,-1*$)),f.push(this.productions_[j[1]][0]),C.push(nt.$),i.push(nt._$),qt=w[f[f.length-2]][f[f.length-1]],f.push(qt);break;case 3:return!0}}return!0},"parse")},v=(function(){var y={EOF:1,parseError:l(function(d,f){if(this.yy.parser)this.yy.parser.parseError(d,f);else throw new Error(d)},"parseError"),setInput:l(function(a,d){return this.yy=d||this.yy||{},this._input=a,this._more=this._backtrack=this.done=!1,this.yylineno=this.yyleng=0,this.yytext=this.matched=this.match="",this.conditionStack=["INITIAL"],this.yylloc={first_line:1,first_column:0,last_line:1,last_column:0},this.options.ranges&&(this.yylloc.range=[0,0]),this.offset=0,this},"setInput"),input:l(function(){var a=this._input[0];this.yytext+=a,this.yyleng++,this.offset++,this.match+=a,this.matched+=a;var d=a.match(/(?:\r\n?|\n).*/g);return d?(this.yylineno++,this.yylloc.last_line++):this.yylloc.last_column++,this.options.ranges&&this.yylloc.range[1]++,this._input=this._input.slice(1),a},"input"),unput:l(function(a){var d=a.length,f=a.split(/(?:\r\n?|\n)/g);this._input=a+this._input,this.yytext=this.yytext.substr(0,this.yytext.length-d),this.offset-=d;var u=this.match.split(/(?:\r\n?|\n)/g);this.match=this.match.substr(0,this.match.length-1),this.matched=this.matched.substr(0,this.matched.length-1),f.length-1&&(this.yylineno-=f.length-1);var C=this.yylloc.range;return this.yylloc={first_line:this.yylloc.first_line,last_line:this.yylineno+1,first_column:this.yylloc.first_column,last_column:f?(f.length===u.length?this.yylloc.first_column:0)+u[u.length-f.length].length-f[0].length:this.yylloc.first_column-d},this.options.ranges&&(this.yylloc.range=[C[0],C[0]+this.yyleng-d]),this.yyleng=this.yytext.length,this},"unput"),more:l(function(){return this._more=!0,this},"more"),reject:l(function(){if(this.options.backtrack_lexer)this._backtrack=!0;else return this.parseError("Lexical error on line "+(this.yylineno+1)+`. You can only invoke reject() in the lexer when the lexer is of the backtracking persuasion (options.backtrack_lexer = true).
`+this.showPosition(),{text:"",token:null,line:this.yylineno});return this},"reject"),less:l(function(a){this.unput(this.match.slice(a))},"less"),pastInput:l(function(){var a=this.matched.substr(0,this.matched.length-this.match.length);return(a.length>20?"...":"")+a.substr(-20).replace(/\n/g,"")},"pastInput"),upcomingInput:l(function(){var a=this.match;return a.length<20&&(a+=this._input.substr(0,20-a.length)),(a.substr(0,20)+(a.length>20?"...":"")).replace(/\n/g,"")},"upcomingInput"),showPosition:l(function(){var a=this.pastInput(),d=new Array(a.length+1).join("-");return a+this.upcomingInput()+`
`+d+"^"},"showPosition"),test_match:l(function(a,d){var f,u,C;if(this.options.backtrack_lexer&&(C={yylineno:this.yylineno,yylloc:{first_line:this.yylloc.first_line,last_line:this.last_line,first_column:this.yylloc.first_column,last_column:this.yylloc.last_column},yytext:this.yytext,match:this.match,matches:this.matches,matched:this.matched,yyleng:this.yyleng,offset:this.offset,_more:this._more,_input:this._input,yy:this.yy,conditionStack:this.conditionStack.slice(0),done:this.done},this.options.ranges&&(C.yylloc.range=this.yylloc.range.slice(0))),u=a[0].match(/(?:\r\n?|\n).*/g),u&&(this.yylineno+=u.length),this.yylloc={first_line:this.yylloc.last_line,last_line:this.yylineno+1,first_column:this.yylloc.last_column,last_column:u?u[u.length-1].length-u[u.length-1].match(/\r?\n?/)[0].length:this.yylloc.last_column+a[0].length},this.yytext+=a[0],this.match+=a[0],this.matches=a,this.yyleng=this.yytext.length,this.options.ranges&&(this.yylloc.range=[this.offset,this.offset+=this.yyleng]),this._more=!1,this._backtrack=!1,this._input=this._input.slice(a[0].length),this.matched+=a[0],f=this.performAction.call(this,this.yy,this,d,this.conditionStack[this.conditionStack.length-1]),this.done&&this._input&&(this.done=!1),f)return f;if(this._backtrack){for(var i in C)this[i]=C[i];return!1}return!1},"test_match"),next:l(function(){if(this.done)return this.EOF;this._input||(this.done=!0);var a,d,f,u;this._more||(this.yytext="",this.match="");for(var C=this._currentRules(),i=0;i<C.length;i++)if(f=this._input.match(this.rules[C[i]]),f&&(!d||f[0].length>d[0].length)){if(d=f,u=i,this.options.backtrack_lexer){if(a=this.test_match(f,C[i]),a!==!1)return a;if(this._backtrack){d=!1;continue}else return!1}else if(!this.options.flex)break}return d?(a=this.test_match(d,C[u]),a!==!1?a:!1):this._input===""?this.EOF:this.parseError("Lexical error on line "+(this.yylineno+1)+`. Unrecognized text.
`+this.showPosition(),{text:"",token:null,line:this.yylineno})},"next"),lex:l(function(){var d=this.next();return d||this.lex()},"lex"),begin:l(function(d){this.conditionStack.push(d)},"begin"),popState:l(function(){var d=this.conditionStack.length-1;return d>0?this.conditionStack.pop():this.conditionStack[0]},"popState"),_currentRules:l(function(){return this.conditionStack.length&&this.conditionStack[this.conditionStack.length-1]?this.conditions[this.conditionStack[this.conditionStack.length-1]].rules:this.conditions.INITIAL.rules},"_currentRules"),topState:l(function(d){return d=this.conditionStack.length-1-Math.abs(d||0),d>=0?this.conditionStack[d]:"INITIAL"},"topState"),pushState:l(function(d){this.begin(d)},"pushState"),stateStackSize:l(function(){return this.conditionStack.length},"stateStackSize"),options:{"case-insensitive":!0},performAction:l(function(d,f,u,C){switch(u){case 0:return this.begin("open_directive"),"open_directive";case 1:return this.begin("acc_title"),31;case 2:return this.popState(),"acc_title_value";case 3:return this.begin("acc_descr"),33;case 4:return this.popState(),"acc_descr_value";case 5:this.begin("acc_descr_multiline");break;case 6:this.popState();break;case 7:return"acc_descr_multiline_value";case 8:break;case 9:break;case 10:break;case 11:return 10;case 12:break;case 13:break;case 14:this.begin("href");break;case 15:this.popState();break;case 16:return 43;case 17:this.begin("callbackname");break;case 18:this.popState();break;case 19:this.popState(),this.begin("callbackargs");break;case 20:return 41;case 21:this.popState();break;case 22:return 42;case 23:this.begin("click");break;case 24:this.popState();break;case 25:return 40;case 26:return 4;case 27:return 22;case 28:return 23;case 29:return 24;case 30:return 25;case 31:return 26;case 32:return 28;case 33:return 27;case 34:return 29;case 35:return 12;case 36:return 13;case 37:return 14;case 38:return 15;case 39:return 16;case 40:return 17;case 41:return 18;case 42:return 20;case 43:return 21;case 44:return"date";case 45:return 30;case 46:return"accDescription";case 47:return 36;case 48:return 38;case 49:return 39;case 50:return":";case 51:return 6;case 52:return"INVALID"}},"anonymous"),rules:[/^(?:%%\{)/i,/^(?:accTitle\s*:\s*)/i,/^(?:(?!\n||)*[^\n]*)/i,/^(?:accDescr\s*:\s*)/i,/^(?:(?!\n||)*[^\n]*)/i,/^(?:accDescr\s*\{\s*)/i,/^(?:[\}])/i,/^(?:[^\}]*)/i,/^(?:%%(?!\{)*[^\n]*)/i,/^(?:[^\}]%%*[^\n]*)/i,/^(?:%%*[^\n]*[\n]*)/i,/^(?:[\n]+)/i,/^(?:\s+)/i,/^(?:%[^\n]*)/i,/^(?:href[\s]+["])/i,/^(?:["])/i,/^(?:[^"]*)/i,/^(?:call[\s]+)/i,/^(?:\([\s]*\))/i,/^(?:\()/i,/^(?:[^(]*)/i,/^(?:\))/i,/^(?:[^)]*)/i,/^(?:click[\s]+)/i,/^(?:[\s\n])/i,/^(?:[^\s\n]*)/i,/^(?:gantt\b)/i,/^(?:dateFormat\s[^#\n;]+)/i,/^(?:inclusiveEndDates\b)/i,/^(?:topAxis\b)/i,/^(?:axisFormat\s[^#\n;]+)/i,/^(?:tickInterval\s[^#\n;]+)/i,/^(?:includes\s[^#\n;]+)/i,/^(?:excludes\s[^#\n;]+)/i,/^(?:todayMarker\s[^\n;]+)/i,/^(?:weekday\s+monday\b)/i,/^(?:weekday\s+tuesday\b)/i,/^(?:weekday\s+wednesday\b)/i,/^(?:weekday\s+thursday\b)/i,/^(?:weekday\s+friday\b)/i,/^(?:weekday\s+saturday\b)/i,/^(?:weekday\s+sunday\b)/i,/^(?:weekend\s+friday\b)/i,/^(?:weekend\s+saturday\b)/i,/^(?:\d\d\d\d-\d\d-\d\d\b)/i,/^(?:title\s[^\n]+)/i,/^(?:accDescription\s[^#\n;]+)/i,/^(?:section\s[^\n]+)/i,/^(?:[^:\n]+)/i,/^(?::[^#\n;]+)/i,/^(?::)/i,/^(?:$)/i,/^(?:.)/i],conditions:{acc_descr_multiline:{rules:[6,7],inclusive:!1},acc_descr:{rules:[4],inclusive:!1},acc_title:{rules:[2],inclusive:!1},callbackargs:{rules:[21,22],inclusive:!1},callbackname:{rules:[18,19,20],inclusive:!1},href:{rules:[15,16],inclusive:!1},click:{rules:[24,25],inclusive:!1},INITIAL:{rules:[0,1,3,5,8,9,10,11,12,13,14,17,23,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52],inclusive:!0}}};return y})();k.lexer=v;function g(){this.yy={}}return l(g,"Parser"),g.prototype=k,k.Parser=g,new g})();Et.parser=Et;var Ue=Et;R.extend(we);R.extend(_e);R.extend(Ce);var Zt={friday:5,saturday:6},J="",Lt="",Mt=void 0,Ot="",ct=[],lt=[],Vt=new Map,Rt=[],Tt=[],ut="",Wt="",ie=["active","done","crit","milestone","vert"],Pt=[],st="",ft=!1,Nt=!1,Yt="sunday",xt="saturday",It=0,Ge=l(function(){Rt=[],Tt=[],ut="",Pt=[],pt=0,Ft=void 0,vt=void 0,M=[],J="",Lt="",Wt="",Mt=void 0,Ot="",ct=[],lt=[],ft=!1,Nt=!1,It=0,Vt=new Map,st="",xe(),Yt="sunday",xt="saturday"},"clear"),Ke=l(function(t){st=t},"setDiagramId"),Je=l(function(t){Lt=t},"setAxisFormat"),Qe=l(function(){return Lt},"getAxisFormat"),Ze=l(function(t){Mt=t},"setTickInterval"),$e=l(function(){return Mt},"getTickInterval"),ti=l(function(t){Ot=t},"setTodayMarker"),ei=l(function(){return Ot},"getTodayMarker"),ii=l(function(t){J=t},"setDateFormat"),ri=l(function(){ft=!0},"enableInclusiveEndDates"),ni=l(function(){return ft},"endDatesAreInclusive"),si=l(function(){Nt=!0},"enableTopAxis"),ai=l(function(){return Nt},"topAxisEnabled"),oi=l(function(t){Wt=t},"setDisplayMode"),ci=l(function(){return Wt},"getDisplayMode"),li=l(function(){return J},"getDateFormat"),re=l((t,e)=>{const r=e.toLowerCase().split(/[\s,]+/).filter(n=>n!=="");return[...new Set([...t,...r])]},"mergeTokens"),ui=l(function(t){ct=re(ct,t)},"setIncludes"),di=l(function(){return ct},"getIncludes"),fi=l(function(t){lt=re(lt,t)},"setExcludes"),hi=l(function(){return lt},"getExcludes"),ki=l(function(){return Vt},"getLinks"),mi=l(function(t){ut=t,Rt.push(t)},"addSection"),yi=l(function(){return Rt},"getSections"),gi=l(function(){let t=$t();const e=10;let r=0;for(;!t&&r<e;)t=$t(),r++;return Tt=M,Tt},"getTasks"),ne=l(function(t,e,r,n){const s=t.format(e.trim()),h=t.format("YYYY-MM-DD");return n.includes(s)||n.includes(h)?!1:r.includes("weekends")&&(t.isoWeekday()===Zt[xt]||t.isoWeekday()===Zt[xt]+1)||r.includes(t.format("dddd").toLowerCase())?!0:r.includes(s)||r.includes(h)},"isInvalidDate"),pi=l(function(t){Yt=t},"setWeekday"),vi=l(function(){return Yt},"getWeekday"),Ti=l(function(t){xt=t},"setWeekend"),se=l(function(t,e,r,n){if(!r.length||t.manualEndTime)return;let s;t.startTime instanceof Date?s=R(t.startTime):s=R(t.startTime,e,!0),s=s.add(1,"d");let h;t.endTime instanceof Date?h=R(t.endTime):h=R(t.endTime,e,!0);const[m,S]=xi(s,h,e,r,n);t.endTime=m.toDate(),t.renderEndTime=S},"checkTaskDates"),xi=l(function(t,e,r,n,s){let h=!1,m=null;const S=e.add(1e4,"d");for(;t<=e;){if(h||(m=e.toDate()),h=ne(t,r,n,s),h&&(e=e.add(1,"d"),e>S))throw new Error("Failed to find a valid date that was not excluded by `excludes` after 10,000 iterations.");t=t.add(1,"d")}return[e,m]},"fixTaskDates"),At=l(function(t,e,r){if(r=r.trim(),l(S=>{const E=S.trim();return E==="x"||E==="X"},"isTimestampFormat")(e)&&/^\d+$/.test(r))return new Date(Number(r));const h=/^after\s+(?<ids>[\d\w- ]+)/.exec(r);if(h!==null){let S=null;for(const O of h.groups.ids.split(" ")){let I=rt(O);I!==void 0&&(!S||I.endTime>S.endTime)&&(S=I)}if(S)return S.endTime;const E=new Date;return E.setHours(0,0,0,0),E}let m=R(r,e.trim(),!0);if(m.isValid())return m.toDate();{it.debug("Invalid date:"+r),it.debug("With date format:"+e.trim());const S=new Date(r);if(S===void 0||isNaN(S.getTime())||S.getFullYear()<-1e4||S.getFullYear()>1e4)throw new Error("Invalid date:"+r);return S}},"getStartDate"),ae=l(function(t){const e=/^(\d+(?:\.\d+)?)([Mdhmswy]|ms)$/.exec(t.trim());return e!==null?[Number.parseFloat(e[1]),e[2]]:[NaN,"ms"]},"parseDuration"),oe=l(function(t,e,r,n=!1){r=r.trim();const h=/^until\s+(?<ids>[\d\w- ]+)/.exec(r);if(h!==null){let I=null;for(const _ of h.groups.ids.split(" ")){let p=rt(_);p!==void 0&&(!I||p.startTime<I.startTime)&&(I=p)}if(I)return I.startTime;const P=new Date;return P.setHours(0,0,0,0),P}let m=R(r,e.trim(),!0);if(m.isValid())return n&&(m=m.add(1,"d")),m.toDate();let S=R(t);const[E,O]=ae(r);if(!Number.isNaN(E)){const I=S.add(E,O);I.isValid()&&(S=I)}return S.toDate()},"getEndDate"),pt=0,ot=l(function(t){return t===void 0?(pt=pt+1,"task"+pt):t},"parseId"),bi=l(function(t,e){let r;e.substr(0,1)===":"?r=e.substr(1,e.length):r=e;const n=r.split(","),s={};zt(n,s,ie);for(let m=0;m<n.length;m++)n[m]=n[m].trim();let h="";switch(n.length){case 1:s.id=ot(),s.startTime=t.endTime,h=n[0];break;case 2:s.id=ot(),s.startTime=At(void 0,J,n[0]),h=n[1];break;case 3:s.id=ot(n[0]),s.startTime=At(void 0,J,n[1]),h=n[2];break}return h&&(s.endTime=oe(s.startTime,J,h,ft),s.manualEndTime=R(h,"YYYY-MM-DD",!0).isValid(),se(s,J,lt,ct)),s},"compileData"),wi=l(function(t,e){let r;e.substr(0,1)===":"?r=e.substr(1,e.length):r=e;const n=r.split(","),s={};zt(n,s,ie);for(let h=0;h<n.length;h++)n[h]=n[h].trim();switch(n.length){case 1:s.id=ot(),s.startTime={type:"prevTaskEnd",id:t},s.endTime={data:n[0]};break;case 2:s.id=ot(),s.startTime={type:"getStartDate",startData:n[0]},s.endTime={data:n[1]};break;case 3:s.id=ot(n[0]),s.startTime={type:"getStartDate",startData:n[1]},s.endTime={data:n[2]};break}return s},"parseData"),Ft,vt,M=[],ce={},_i=l(function(t,e){const r={section:ut,type:ut,processed:!1,manualEndTime:!1,renderEndTime:null,raw:{data:e},task:t,classes:[]},n=wi(vt,e);r.raw.startTime=n.startTime,r.raw.endTime=n.endTime,r.id=n.id,r.prevTaskId=vt,r.active=n.active,r.done=n.done,r.crit=n.crit,r.milestone=n.milestone,r.vert=n.vert,r.vert?r.order=-1:(r.order=It,It++);const s=M.push(r);vt=r.id,ce[r.id]=s-1},"addTask"),rt=l(function(t){const e=ce[t];return M[e]},"findTaskById"),Ci=l(function(t,e){const r={section:ut,type:ut,description:t,task:t,classes:[]},n=bi(Ft,e);r.startTime=n.startTime,r.endTime=n.endTime,r.id=n.id,r.active=n.active,r.done=n.done,r.crit=n.crit,r.milestone=n.milestone,r.vert=n.vert,Ft=r,Tt.push(r)},"addTaskOrg"),$t=l(function(){const t=l(function(r){const n=M[r];let s="";switch(M[r].raw.startTime.type){case"prevTaskEnd":{const h=rt(n.prevTaskId);n.startTime=h.endTime;break}case"getStartDate":s=At(void 0,J,M[r].raw.startTime.startData),s&&(M[r].startTime=s);break}return M[r].startTime&&(M[r].endTime=oe(M[r].startTime,J,M[r].raw.endTime.data,ft),M[r].endTime&&(M[r].processed=!0,M[r].manualEndTime=R(M[r].raw.endTime.data,"YYYY-MM-DD",!0).isValid(),se(M[r],J,lt,ct))),M[r].processed},"compileTask");let e=!0;for(const[r,n]of M.entries())t(r),e=e&&n.processed;return e},"compileTasks"),Di=l(function(t,e){let r=e;at().securityLevel!=="loose"&&(r=Te.sanitizeUrl(e)),t.split(",").forEach(function(n){rt(n)!==void 0&&(ue(n,()=>{window.open(r,"_self")}),Vt.set(n,r))}),le(t,"clickable")},"setLink"),le=l(function(t,e){t.split(",").forEach(function(r){let n=rt(r);n!==void 0&&n.classes.push(e)})},"setClass"),Si=l(function(t,e,r){if(at().securityLevel!=="loose"||e===void 0)return;let n=[];if(typeof r=="string"){n=r.split(/,(?=(?:(?:[^"]*"){2})*[^"]*$)/);for(let h=0;h<n.length;h++){let m=n[h].trim();m.startsWith('"')&&m.endsWith('"')&&(m=m.substr(1,m.length-2)),n[h]=m}}n.length===0&&n.push(t),rt(t)!==void 0&&ue(t,()=>{be.runFunc(e,...n)})},"setClickFun"),ue=l(function(t,e){Pt.push(function(){const r=st?`${st}-${t}`:t,n=document.querySelector(`[id="${r}"]`);n!==null&&n.addEventListener("click",function(){e()})},function(){const r=st?`${st}-${t}`:t,n=document.querySelector(`[id="${r}-text"]`);n!==null&&n.addEventListener("click",function(){e()})})},"pushFun"),Ei=l(function(t,e,r){t.split(",").forEach(function(n){Si(n,e,r)}),le(t,"clickable")},"setClickEvent"),Ii=l(function(t){Pt.forEach(function(e){e(t)})},"bindFunctions"),Ai={getConfig:l(()=>at().gantt,"getConfig"),clear:Ge,setDateFormat:ii,getDateFormat:li,enableInclusiveEndDates:ri,endDatesAreInclusive:ni,enableTopAxis:si,topAxisEnabled:ai,setAxisFormat:Je,getAxisFormat:Qe,setTickInterval:Ze,getTickInterval:$e,setTodayMarker:ti,getTodayMarker:ei,setAccTitle:ge,getAccTitle:ye,setDiagramTitle:me,getDiagramTitle:ke,setDiagramId:Ke,setDisplayMode:oi,getDisplayMode:ci,setAccDescription:he,getAccDescription:fe,addSection:mi,getSections:yi,getTasks:gi,addTask:_i,findTaskById:rt,addTaskOrg:Ci,setIncludes:ui,getIncludes:di,setExcludes:fi,getExcludes:hi,setClickEvent:Ei,setLink:Di,getLinks:ki,bindFunctions:Ii,parseDuration:ae,isInvalidDate:ne,setWeekday:pi,getWeekday:vi,setWeekend:Ti};function zt(t,e,r){let n=!0;for(;n;)n=!1,r.forEach(function(s){const h="^\\s*"+s+"\\s*$",m=new RegExp(h);t[0].match(m)&&(e[s]=!0,t.shift(1),n=!0)})}l(zt,"getTaskTags");R.extend(De);var Fi=l(function(){it.debug("Something is calling, setConf, remove the call")},"setConf"),te={monday:We,tuesday:Re,wednesday:Ve,thursday:Oe,friday:Me,saturday:Le,sunday:Fe},Li=l((t,e)=>{let r=[...t].map(()=>-1/0),n=[...t].sort((h,m)=>h.startTime-m.startTime||h.order-m.order),s=0;for(const h of n)for(let m=0;m<r.length;m++)if(h.startTime>=r[m]){r[m]=h.endTime,h.order=m+e,m>s&&(s=m);break}return s},"getMaxIntersections"),tt,Dt=1e4,Mi=l(function(t,e,r,n){const s=at().gantt;n.db.setDiagramId(e);const h=at().securityLevel;let m;h==="sandbox"&&(m=mt("#i"+e));const S=h==="sandbox"?mt(m.nodes()[0].contentDocument.body):mt("body"),E=h==="sandbox"?m.nodes()[0].contentDocument:document,O=E.getElementById(e);tt=O.parentElement.offsetWidth,tt===void 0&&(tt=1200),s.useWidth!==void 0&&(tt=s.useWidth);const I=n.db.getTasks(),P=I.filter(k=>!k.vert);let _=[];for(const k of P)_.push(k.type);_=K(_);const p={};let X=2*s.topPadding;if(n.db.getDisplayMode()==="compact"||s.displayMode==="compact"){const k={};for(const g of P)k[g.section]===void 0?k[g.section]=[g]:k[g.section].push(g);let v=0;for(const g of Object.keys(k)){const y=Li(k[g],v)+1;v+=y,X+=y*(s.barHeight+s.barGap),p[g]=y}}else{X+=P.length*(s.barHeight+s.barGap);for(const k of _)p[k]=P.filter(v=>v.type===k).length}O.setAttribute("viewBox","0 0 "+tt+" "+X);const N=S.select(`[id="${e}"]`),D=Se().domain([Ee(I,function(k){return k.startTime}),Ie(I,function(k){return k.endTime})]).rangeRound([0,tt-s.leftPadding-s.rightPadding]);function Q(k,v){const g=k.startTime,y=v.startTime;let a=0;return g>y?a=1:g<y&&(a=-1),a}l(Q,"taskCompare"),I.sort(Q),H(I,tt,X),pe(N,X,tt,s.useMaxWidth),N.append("text").text(n.db.getDiagramTitle()).attr("x",tt/2).attr("y",s.titleTopMargin).attr("class","titleText");function H(k,v,g){const y=s.barHeight,a=y+s.barGap,d=s.topPadding,f=s.leftPadding,u=Ae().domain([0,_.length]).range(["#00B9FA","#F95002"]).interpolate(Pe);G(a,d,f,v,g,k,n.db.getExcludes(),n.db.getIncludes()),q(f,d,v,g),U(k,a,d,f,y,u,v),W(a,d),Z(f,d,v,g)}l(H,"makeGantt");function U(k,v,g,y,a,d,f){k.sort((o,T)=>o.vert===T.vert?0:o.vert?1:-1);const u=k.filter(o=>!o.vert),i=[...new Set(u.map(o=>o.order))].map(o=>u.find(T=>T.order===o));N.append("g").selectAll("rect").data(i).enter().append("rect").attr("x",0).attr("y",function(o,T){return T=o.order,T*v+g-2}).attr("width",function(){return f-s.rightPadding/2}).attr("height",v).attr("class",function(o){for(const[T,x]of _.entries())if(o.type===x)return"section section"+T%s.numberSectionStyles;return"section section0"}).enter();const w=N.append("g").selectAll("rect").data(k).enter(),c=n.db.getLinks();if(w.append("rect").attr("id",function(o){return e+"-"+o.id}).attr("rx",3).attr("ry",3).attr("x",function(o){return o.milestone?D(o.startTime)+y+.5*(D(o.endTime)-D(o.startTime))-.5*a:D(o.startTime)+y}).attr("y",function(o,T){return T=o.order,o.vert?s.gridLineStartPadding:T*v+g}).attr("width",function(o){return o.milestone?a:o.vert?.08*a:D(o.renderEndTime||o.endTime)-D(o.startTime)}).attr("height",function(o){return o.vert?u.length*(s.barHeight+s.barGap)+s.barHeight*2:a}).attr("transform-origin",function(o,T){return T=o.order,(D(o.startTime)+y+.5*(D(o.endTime)-D(o.startTime))).toString()+"px "+(T*v+g+.5*a).toString()+"px"}).attr("class",function(o){const T="task";let x="";o.classes.length>0&&(x=o.classes.join(" "));let A=0;for(const[L,F]of _.entries())o.type===F&&(A=L%s.numberSectionStyles);let b="";return o.active?o.crit?b+=" activeCrit":b=" active":o.done?o.crit?b=" doneCrit":b=" done":o.crit&&(b+=" crit"),b.length===0&&(b=" task"),o.milestone&&(b=" milestone "+b),o.vert&&(b=" vert "+b),b+=A,b+=" "+x,T+b}),w.append("text").attr("id",function(o){return e+"-"+o.id+"-text"}).text(function(o){return o.task}).attr("font-size",s.fontSize).attr("x",function(o){let T=D(o.startTime),x=D(o.renderEndTime||o.endTime);if(o.milestone&&(T+=.5*(D(o.endTime)-D(o.startTime))-.5*a,x=T+a),o.vert)return D(o.startTime)+y;const A=this.getBBox().width;return A>x-T?x+A+1.5*s.leftPadding>f?T+y-5:x+y+5:(x-T)/2+T+y}).attr("y",function(o,T){return o.vert?s.gridLineStartPadding+u.length*(s.barHeight+s.barGap)+60:(T=o.order,T*v+s.barHeight/2+(s.fontSize/2-2)+g)}).attr("text-height",a).attr("class",function(o){const T=D(o.startTime);let x=D(o.endTime);o.milestone&&(x=T+a);const A=this.getBBox().width;let b="";o.classes.length>0&&(b=o.classes.join(" "));let L=0;for(const[dt,bt]of _.entries())o.type===bt&&(L=dt%s.numberSectionStyles);let F="";return o.active&&(o.crit?F="activeCritText"+L:F="activeText"+L),o.done?o.crit?F=F+" doneCritText"+L:F=F+" doneText"+L:o.crit&&(F=F+" critText"+L),o.milestone&&(F+=" milestoneText"),o.vert&&(F+=" vertText"),A>x-T?x+A+1.5*s.leftPadding>f?b+" taskTextOutsideLeft taskTextOutside"+L+" "+F:b+" taskTextOutsideRight taskTextOutside"+L+" "+F+" width-"+A:b+" taskText taskText"+L+" "+F+" width-"+A}),at().securityLevel==="sandbox"){let o;o=mt("#i"+e);const T=o.nodes()[0].contentDocument;w.filter(function(x){return c.has(x.id)}).each(function(x){var A=T.querySelector("#"+CSS.escape(e+"-"+x.id)),b=T.querySelector("#"+CSS.escape(e+"-"+x.id+"-text"));const L=A.parentNode;var F=T.createElement("a");F.setAttribute("xlink:href",c.get(x.id)),F.setAttribute("target","_top"),L.appendChild(F),F.appendChild(A),F.appendChild(b)})}}l(U,"drawRects");function G(k,v,g,y,a,d,f,u){if(f.length===0&&u.length===0)return;let C,i;for(const{startTime:x,endTime:A}of d)(C===void 0||x<C)&&(C=x),(i===void 0||A>i)&&(i=A);if(!C||!i)return;if(R(i).diff(R(C),"year")>5){it.warn("The difference between the min and max time is more than 5 years. This will cause performance issues. Skipping drawing exclude days.");return}const w=n.db.getDateFormat(),c=[];let V=null,o=R(C);for(;o.valueOf()<=i;)n.db.isInvalidDate(o,w,f,u)?V?V.end=o:V={start:o,end:o}:V&&(c.push(V),V=null),o=o.add(1,"d");N.append("g").selectAll("rect").data(c).enter().append("rect").attr("id",x=>e+"-exclude-"+x.start.format("YYYY-MM-DD")).attr("x",x=>D(x.start.startOf("day"))+g).attr("y",s.gridLineStartPadding).attr("width",x=>D(x.end.endOf("day"))-D(x.start.startOf("day"))).attr("height",a-v-s.gridLineStartPadding).attr("transform-origin",function(x,A){return(D(x.start)+g+.5*(D(x.end)-D(x.start))).toString()+"px "+(A*k+.5*a).toString()+"px"}).attr("class","exclude-range")}l(G,"drawExcludeDays");function B(k,v,g,y){if(g<=0||k>v)return 1/0;const a=v-k,d=R.duration({[y??"day"]:g}).asMilliseconds();return d<=0?1/0:Math.ceil(a/d)}l(B,"getEstimatedTickCount");function q(k,v,g,y){const a=n.db.getDateFormat(),d=n.db.getAxisFormat();let f;d?f=d:a==="D"?f="%d":f=s.axisFormat??"%Y-%m-%d";let u=He(D).tickSize(-y+v+s.gridLineStartPadding).tickFormat(jt(f));const i=/^([1-9]\d*)(millisecond|second|minute|hour|day|week|month)$/.exec(n.db.getTickInterval()||s.tickInterval);if(i!==null){const w=parseInt(i[1],10);if(isNaN(w)||w<=0)it.warn(`Invalid tick interval value: "${i[1]}". Skipping custom tick interval.`);else{const c=i[2],V=n.db.getWeekday()||s.weekday,o=D.domain(),T=o[0],x=o[1],A=B(T,x,w,c);if(A>Dt)it.warn(`The tick interval "${w}${c}" would generate ${A} ticks, which exceeds the maximum allowed (${Dt}). This may indicate an invalid date or time range. Skipping custom tick interval.`);else switch(c){case"millisecond":u.ticks(Jt.every(w));break;case"second":u.ticks(Kt.every(w));break;case"minute":u.ticks(Gt.every(w));break;case"hour":u.ticks(Ut.every(w));break;case"day":u.ticks(Ht.every(w));break;case"week":u.ticks(te[V].every(w));break;case"month":u.ticks(Xt.every(w));break}}}if(N.append("g").attr("class","grid").attr("transform","translate("+k+", "+(y-50)+")").call(u).selectAll("text").style("text-anchor","middle").attr("fill","#000").attr("stroke","none").attr("font-size",10).attr("dy","1em"),n.db.topAxisEnabled()||s.topAxis){let w=Xe(D).tickSize(-y+v+s.gridLineStartPadding).tickFormat(jt(f));if(i!==null){const c=parseInt(i[1],10);if(isNaN(c)||c<=0)it.warn(`Invalid tick interval value: "${i[1]}". Skipping custom tick interval.`);else{const V=i[2],o=n.db.getWeekday()||s.weekday,T=D.domain(),x=T[0],A=T[1];if(B(x,A,c,V)<=Dt)switch(V){case"millisecond":w.ticks(Jt.every(c));break;case"second":w.ticks(Kt.every(c));break;case"minute":w.ticks(Gt.every(c));break;case"hour":w.ticks(Ut.every(c));break;case"day":w.ticks(Ht.every(c));break;case"week":w.ticks(te[o].every(c));break;case"month":w.ticks(Xt.every(c));break}}}N.append("g").attr("class","grid").attr("transform","translate("+k+", "+v+")").call(w).selectAll("text").style("text-anchor","middle").attr("fill","#000").attr("stroke","none").attr("font-size",10)}}l(q,"makeGrid");function W(k,v){let g=0;const y=Object.keys(p).map(a=>[a,p[a]]);N.append("g").selectAll("text").data(y).enter().append(function(a){const d=a[0].split(ve.lineBreakRegex),f=-(d.length-1)/2,u=E.createElementNS("http://www.w3.org/2000/svg","text");u.setAttribute("dy",f+"em");for(const[C,i]of d.entries()){const w=E.createElementNS("http://www.w3.org/2000/svg","tspan");w.setAttribute("alignment-baseline","central"),w.setAttribute("x","10"),C>0&&w.setAttribute("dy","1em"),w.textContent=i,u.appendChild(w)}return u}).attr("x",10).attr("y",function(a,d){if(d>0)for(let f=0;f<d;f++)return g+=y[d-1][1],a[1]*k/2+g*k+v;else return a[1]*k/2+v}).attr("font-size",s.sectionFontSize).attr("class",function(a){for(const[d,f]of _.entries())if(a[0]===f)return"sectionTitle sectionTitle"+d%s.numberSectionStyles;return"sectionTitle"})}l(W,"vertLabels");function Z(k,v,g,y){const a=n.db.getTodayMarker();if(a==="off")return;const d=N.append("g").attr("class","today"),f=new Date,u=d.append("line");u.attr("x1",D(f)+k).attr("x2",D(f)+k).attr("y1",s.titleTopMargin).attr("y2",y-s.titleTopMargin).attr("class","today"),a!==""&&u.attr("style",a.replace(/,/g,";"))}l(Z,"drawToday");function K(k){const v={},g=[];for(let y=0,a=k.length;y<a;++y)Object.prototype.hasOwnProperty.call(v,k[y])||(v[k[y]]=!0,g.push(k[y]));return g}l(K,"checkUnique")},"draw"),Oi={setConf:Fi,draw:Mi},Vi=l(t=>`
  .mermaid-main-font {
        font-family: ${t.fontFamily};
  }

  .exclude-range {
    fill: ${t.excludeBkgColor};
  }

  .section {
    stroke: none;
    opacity: 0.2;
  }

  .section0 {
    fill: ${t.sectionBkgColor};
  }

  .section2 {
    fill: ${t.sectionBkgColor2};
  }

  .section1,
  .section3 {
    fill: ${t.altSectionBkgColor};
    opacity: 0.2;
  }

  .sectionTitle0 {
    fill: ${t.titleColor};
  }

  .sectionTitle1 {
    fill: ${t.titleColor};
  }

  .sectionTitle2 {
    fill: ${t.titleColor};
  }

  .sectionTitle3 {
    fill: ${t.titleColor};
  }

  .sectionTitle {
    text-anchor: start;
    font-family: ${t.fontFamily};
  }


  /* Grid and axis */

  .grid .tick {
    stroke: ${t.gridColor};
    opacity: 0.8;
    shape-rendering: crispEdges;
  }

  .grid .tick text {
    font-family: ${t.fontFamily};
    fill: ${t.textColor};
  }

  .grid path {
    stroke-width: 0;
  }


  /* Today line */

  .today {
    fill: none;
    stroke: ${t.todayLineColor};
    stroke-width: 2px;
  }


  /* Task styling */

  /* Default task */

  .task {
    stroke-width: 2;
  }

  .taskText {
    text-anchor: middle;
    font-family: ${t.fontFamily};
  }

  .taskTextOutsideRight {
    fill: ${t.taskTextDarkColor};
    text-anchor: start;
    font-family: ${t.fontFamily};
  }

  .taskTextOutsideLeft {
    fill: ${t.taskTextDarkColor};
    text-anchor: end;
  }


  /* Special case clickable */

  .task.clickable {
    cursor: pointer;
  }

  .taskText.clickable {
    cursor: pointer;
    fill: ${t.taskTextClickableColor} !important;
    font-weight: bold;
  }

  .taskTextOutsideLeft.clickable {
    cursor: pointer;
    fill: ${t.taskTextClickableColor} !important;
    font-weight: bold;
  }

  .taskTextOutsideRight.clickable {
    cursor: pointer;
    fill: ${t.taskTextClickableColor} !important;
    font-weight: bold;
  }


  /* Specific task settings for the sections*/

  .taskText0,
  .taskText1,
  .taskText2,
  .taskText3 {
    fill: ${t.taskTextColor};
  }

  .task0,
  .task1,
  .task2,
  .task3 {
    fill: ${t.taskBkgColor};
    stroke: ${t.taskBorderColor};
  }

  .taskTextOutside0,
  .taskTextOutside2
  {
    fill: ${t.taskTextOutsideColor};
  }

  .taskTextOutside1,
  .taskTextOutside3 {
    fill: ${t.taskTextOutsideColor};
  }


  /* Active task */

  .active0,
  .active1,
  .active2,
  .active3 {
    fill: ${t.activeTaskBkgColor};
    stroke: ${t.activeTaskBorderColor};
  }

  .activeText0,
  .activeText1,
  .activeText2,
  .activeText3 {
    fill: ${t.taskTextDarkColor} !important;
  }


  /* Completed task */

  .done0,
  .done1,
  .done2,
  .done3 {
    stroke: ${t.doneTaskBorderColor};
    fill: ${t.doneTaskBkgColor};
    stroke-width: 2;
  }

  .doneText0,
  .doneText1,
  .doneText2,
  .doneText3 {
    fill: ${t.taskTextDarkColor} !important;
  }

  /* Done task text displayed outside the bar sits against the diagram background,
     not against the done-task bar, so it must use the outside/contrast color. */
  .doneText0.taskTextOutsideLeft,
  .doneText0.taskTextOutsideRight,
  .doneText1.taskTextOutsideLeft,
  .doneText1.taskTextOutsideRight,
  .doneText2.taskTextOutsideLeft,
  .doneText2.taskTextOutsideRight,
  .doneText3.taskTextOutsideLeft,
  .doneText3.taskTextOutsideRight {
    fill: ${t.taskTextOutsideColor} !important;
  }


  /* Tasks on the critical line */

  .crit0,
  .crit1,
  .crit2,
  .crit3 {
    stroke: ${t.critBorderColor};
    fill: ${t.critBkgColor};
    stroke-width: 2;
  }

  .activeCrit0,
  .activeCrit1,
  .activeCrit2,
  .activeCrit3 {
    stroke: ${t.critBorderColor};
    fill: ${t.activeTaskBkgColor};
    stroke-width: 2;
  }

  .doneCrit0,
  .doneCrit1,
  .doneCrit2,
  .doneCrit3 {
    stroke: ${t.critBorderColor};
    fill: ${t.doneTaskBkgColor};
    stroke-width: 2;
    cursor: pointer;
    shape-rendering: crispEdges;
  }

  .milestone {
    transform: rotate(45deg) scale(0.8,0.8);
  }

  .milestoneText {
    font-style: italic;
  }
  .doneCritText0,
  .doneCritText1,
  .doneCritText2,
  .doneCritText3 {
    fill: ${t.taskTextDarkColor} !important;
  }

  /* Done-crit task text outside the bar — same reasoning as doneText above. */
  .doneCritText0.taskTextOutsideLeft,
  .doneCritText0.taskTextOutsideRight,
  .doneCritText1.taskTextOutsideLeft,
  .doneCritText1.taskTextOutsideRight,
  .doneCritText2.taskTextOutsideLeft,
  .doneCritText2.taskTextOutsideRight,
  .doneCritText3.taskTextOutsideLeft,
  .doneCritText3.taskTextOutsideRight {
    fill: ${t.taskTextOutsideColor} !important;
  }

  .vert {
    stroke: ${t.vertLineColor};
  }

  .vertText {
    font-size: 15px;
    text-anchor: middle;
    fill: ${t.vertLineColor} !important;
  }

  .activeCritText0,
  .activeCritText1,
  .activeCritText2,
  .activeCritText3 {
    fill: ${t.taskTextDarkColor} !important;
  }

  .titleText {
    text-anchor: middle;
    font-size: 18px;
    fill: ${t.titleColor||t.textColor};
    font-family: ${t.fontFamily};
  }
`,"getStyles"),Ri=Vi,ji={parser:Ue,db:Ai,renderer:Oi,styles:Ri};export{ji as diagram};
