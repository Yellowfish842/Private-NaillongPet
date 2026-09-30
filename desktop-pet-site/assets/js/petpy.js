/* ============================================================================
 * petpy.js —— 浏览器内的 Python 子集解释器
 * ----------------------------------------------------------------------------
 * 为桌宠教学站服务：让学员不装 Python 也能在网页里直接跑代码并自动判题。
 *
 * 支持：
 *   变量 / 算术 / 比较 / 逻辑、if-elif-else、while、for-in
 *   函数定义与递归、默认参数、关键字参数、*args / **kwargs
 *   类、继承、实例属性、方法、@property、__init__/__str__/__repr__
 *   字符串、列表、字典、元组（列表/字典/字符串的常用方法）
 *   f-string（含 {x!r} 转换）、列表切片、负数索引、链式比较
 *   import math / random / time；from enum import Enum
 *   内建：print len range int float str bool list dict tuple abs min max
 *         sum round sorted reversed enumerate zip isinstance type repr ord chr
 *         any all divmod hasattr
 *
 * 不支持（会抛 UnsupportedSyntax，界面上会明确提示）：
 *   try/except、装饰器（除 @property）、生成器、推导式、lambda、
 *   多重继承、真正的作用域链、完整标准库
 *
 * 用法：
 *   const py = new PetPy();
 *   const { output, error } = await py.run(code, { onOutput: line => ... });
 * ==========================================================================*/

(function (global) {
  'use strict';

  // ==========================================================================
  // 1. 词法分析
  // ==========================================================================

  const KEYWORDS = new Set([
    'def', 'class', 'if', 'elif', 'else', 'while', 'for', 'in', 'return',
    'break', 'continue', 'pass', 'and', 'or', 'not', 'True', 'False', 'None',
    'import', 'from', 'as', 'global', 'del', 'lambda', 'try', 'except',
    'finally', 'with', 'yield', 'assert', 'raise', 'nonlocal', 'is',
  ]);

  const UNSUPPORTED_KEYWORDS = {
    lambda: 'lambda 表达式', try: 'try/except', except: 'try/except',
    finally: 'try/except', with: 'with 语句', yield: '生成器',
    assert: 'assert', raise: 'raise', nonlocal: 'nonlocal',
    global: 'global 声明',
  };

  const OPERATORS = [
    '**=', '//=', '==', '!=', '<=', '>=', '//', '**', '+=', '-=', '*=',
    '/=', '%=', '->', '@', '=',
    '+', '-', '*', '/', '%', '<', '>', '(', ')', '[', ']', '{', '}',
    ',', ':', '.', ';',
  ];

  class PyError extends Error {
    constructor(kind, message, line) {
      super(message);
      this.kind = kind;       // Python 异常类型名，如 TypeError / NameError
      this.pyMessage = message;
      this.line = line;
    }
  }

  /** 把只读的 Function.prototype.name 换成可写属性 */
  function tagFunction(fn, props) {
    for (const [k, v] of Object.entries(props)) {
      Object.defineProperty(fn, k, {
        value: v, writable: true, enumerable: false, configurable: true,
      });
    }
    return fn;
  }

  function lex(src) {
    const text = src.replace(/\r\n?/g, '\n');
    const lines = text.split('\n');
    const out = [];
    const indents = [0];
    let depth = 0;                  // 括号嵌套深度：>0 表示正在续行
    let pendingIndentCheck = false; // 下一行需要判定缩进
    let expectBlock = false;        // 上一行以冒号结尾，下一行必须缩进

    /** 判断某个物理行是否为空行（只有空白或注释） */
    const isBlank = (line) => line.replace(/#.*$/, '').trim() === '';

    for (let li = 0; li < lines.length; li++) {
      const raw = lines[li];
      const lineNo = li + 1;

      if (depth === 0 && !pendingIndentCheck && !isBlank(raw)) {
        pendingIndentCheck = true;
      }

      // 空行：不产生 token，也不结束逻辑行。
      // 但如果它出现在「待缩进的块」之后，说明这个块并不是真的空——
      // 后续的非空行仍然要按缩进规则处理。
      if (depth === 0 && isBlank(raw)) {
        if (expectBlock) pendingIndentCheck = true;
        continue;
      }

      // --- 行首缩进 ---
      if (depth === 0 && pendingIndentCheck) {
        const expanded = raw.replace(/\t/g, '    ');
        const indent = expanded.match(/^ */)[0].length;
        const top = indents[indents.length - 1];
        out.push({ type: 'NEWLINE' });
        if (indent > top) {
          indents.push(indent);
          out.push({ type: 'INDENT', line: lineNo });
        } else if (indent < top) {
          while (indents.length > 1 && indent < indents[indents.length - 1]) {
            indents.pop();
            out.push({ type: 'DEDENT', line: lineNo });
          }
          if (indent !== indents[indents.length - 1]) {
            throw new PyError('IndentationError',
              `这一行缩进层级不一致（${indent} 个空格，上一层是 ${indents[indents.length - 1]} 个）`,
              lineNo);
          }
        }
        pendingIndentCheck = false;
      }

      // --- 逐字符扫描 ---
      let i = 0;
      let inString = false;      // 三引号跨行时会一直为 true
      let multiIsF = false;      // 多行 f-string：首行是不是 f-string

      while (i < raw.length) {
        const ch = raw[i];

        if (ch === ' ' || ch === '\t') { i++; continue; }
        if (ch === '#' && !inString) break;

        // 字符串（可能带 f / r / b 前缀，也可能是跨行三引号）
        if (ch === '"' || ch === "'") {
          const prefixSrc = inString ? '' : raw.slice(0, i);
          const isF = inString
            ? multiIsF                                  // 续行沿用首行的标记
            : (/^(\s|[rRbBuUfF])*$/.test(prefixSrc) && /[fF]\s*$/.test(prefixSrc));
          const parsed = readString(raw, i, lineNo);
          out.push({ type: 'STRING', value: parsed.value, isF, line: lineNo });
          i = parsed.next;

          if (parsed.open) {
            // 三引号没在本行收尾：一直借后续物理行，直到闭合（docstring 就是这样）。
            // 续行从行首开始找闭合符——闭合行本身可能只有几个引号，
            // 所以不能跳过行首空白。
            const closer = parsed.triple
              ? raw[raw.indexOf(ch)].repeat(3)
              : null;
            inString = true;
            multiIsF = isF;
            while (li + 1 < lines.length) {
              li++;
              const more = readString(lines[li], 0, li + 1, closer);
              out.push({ type: 'STRING', value: more.value, isF, line: li + 1 });
              if (!more.open) { inString = false; break; }
            }
            if (inString) {
              throw new PyError('SyntaxError', '三引号字符串没有闭合', lineNo);
            }
          }
          continue;
        }

        // 数字
        if (/[0-9]/.test(ch)) {
          const m = /^(?:0[xX][0-9a-fA-F]+)|(?:[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)/.exec(raw.slice(i));
          out.push({ type: 'NUMBER', value: m[0], line: lineNo });
          i += m[0].length;
          continue;
        }

        // 标识符 / 关键字
        if (/[A-Za-z_]/.test(ch)) {
          let j = i;
          while (j < raw.length && /[A-Za-z0-9_]/.test(raw[j])) j++;
          const name = raw.slice(i, j);
          // f"..." / f'...' 这种前缀紧跟引号的情况，并入字符串处理
          if (/^[rRbBuUfF]{1,2}$/.test(name) && (raw[j] === '"' || raw[j] === "'")) {
            const parsed = readString(raw, j, lineNo);
            out.push({
              type: 'STRING', value: parsed.value,
              isF: /[fF]/.test(name), line: lineNo,
            });
            i = parsed.next;
            continue;
          }
          if (KEYWORDS.has(name)) out.push({ type: 'KEYWORD', value: name, line: lineNo });
          else out.push({ type: 'NAME', value: name, line: lineNo });
          i = j;
          continue;
        }

        // 运算符
        let matched = null;
        for (const op of OPERATORS) {
          if (raw.startsWith(op, i)) { matched = op; break; }
        }
        if (matched) {
          if (matched === '(' || matched === '[' || matched === '{') depth++;
          if (matched === ')' || matched === ']' || matched === '}') depth--;
          out.push({ type: 'OP', value: matched, line: lineNo });
          i += matched.length;
          continue;
        }

        throw new PyError('SyntaxError', `无法识别的字符 ${JSON.stringify(ch)}`, lineNo);
      }

      if (depth === 0) {
        const last = out[out.length - 1];
        expectBlock = !!(last && last.type === 'OP' && last.value === ':');
        pendingIndentCheck = true;
      }
    }

    if (pendingIndentCheck || expectBlock) out.push({ type: 'NEWLINE' });
    while (indents.length > 1) { indents.pop(); out.push({ type: 'DEDENT', line: lines.length }); }
    out.push({ type: 'EOF' });
    return out;
  }

  /**
   * 读取一个字符串字面量。
   *
   * 两种调用方式：
   *   readString(line, quotePos, lineNo)           —— 首行，从引号位置开始
   *   readString(line, 0, lineNo, closer)          —— 三引号续行，从行首开始找 closer
   *
   * 返回 { value, next, open, triple }：
   *   open 为 true 表示三引号字符串还没闭合，调用方需要继续借后续物理行。
   */
  function readString(raw, start, lineNo, continuationCloser) {
    let i = start;
    let closer;

    if (continuationCloser) {
      closer = continuationCloser;
    } else {
      const quote = raw[start];
      if (quote !== '"' && quote !== "'") {
        throw new PyError('SyntaxError', '这里应该是字符串', lineNo);
      }
      const isTriple = raw.startsWith(quote.repeat(3), start);
      closer = isTriple ? quote.repeat(3) : quote;
      i = start + closer.length;
    }

    const triple = closer.length === 3;
    let value = '';

    while (i < raw.length) {
      if (raw.startsWith(closer, i)) {
        return { value, next: i + closer.length, open: false, triple };
      }
      if (raw[i] === '\\') {
        const esc = raw[i + 1];
        const map = { n: '\n', t: '\t', r: '\r', '\\': '\\', "'": "'", '"': '"', 0: '\0' };
        value += Object.prototype.hasOwnProperty.call(map, esc) ? map[esc] : esc;
        i += 2;
        continue;
      }
      value += raw[i];
      i++;
    }

    // 单引号字符串跨行在 Python 里是语法错误；三引号则可以继续
    if (!triple) throw new PyError('SyntaxError', '字符串没有闭合', lineNo);
    return { value, next: i, open: true, triple: true };
  }

  // ==========================================================================
  // 2. 语法分析
  // ==========================================================================

  class Parser {
    constructor(tokens) {
      this.toks = tokens;
      this.pos = 0;
      this.classDepth = 0;
      this.funcDepth = 0;
    }

    peek(offset = 0) { return this.toks[this.pos + offset] || { type: 'EOF' }; }
    at(type, value) {
      const t = this.peek();
      return t.type === type && (value === undefined || t.value === value);
    }
    atOp(value) { return this.at('OP', value); }
    atKw(value) { return this.at('KEYWORD', value); }
    next() { return this.toks[this.pos++]; }
    expectOp(value) {
      if (!this.atOp(value)) {
        throw new PyError('SyntaxError',
          `这里应该是 ${value}，实际是「${this.describe(this.peek())}」`, this.peek().line);
      }
      return this.next();
    }
    expectKw(value) {
      if (!this.atKw(value)) {
        throw new PyError('SyntaxError',
          `这里应该是 ${value}，实际是「${this.describe(this.peek())}」`, this.peek().line);
      }
      return this.next();
    }
    describe(t) {
      if (t.type === 'EOF') return '文件结尾';
      if (t.type === 'NEWLINE') return '换行';
      if (t.type === 'INDENT') return '缩进';
      if (t.type === 'DEDENT') return '减少缩进';
      return t.value !== undefined ? String(t.value) : t.type;
    }
    skipNewlines() { while (this.at('NEWLINE')) this.next(); }
    expectEol() {
      if (this.at('NEWLINE')) { this.next(); return; }
      if (this.at('EOF')) return;
      throw new PyError('SyntaxError',
        `这一行后面多了内容：「${this.describe(this.peek())}」`, this.peek().line);
    }

    // --- 语句 ---

    parseProgram() {
      const body = [];
      this.skipNewlines();
      while (!this.at('EOF')) body.push(this.statement());
      return { kind: 'Module', body };
    }

    parseBlock() {
      this.expectOp(':');
      this.expectEol();
      this.skipNewlines();
      if (!this.at('INDENT')) {
        throw new PyError('IndentationError',
          '这里有冒号，但后面没有缩进的代码块', this.peek().line);
      }
      this.next();   // 吃掉 INDENT
      this.skipNewlines();
      const body = [];
      while (!this.at('DEDENT') && !this.at('EOF')) {
        body.push(this.statement());
        this.skipNewlines();
      }
      if (this.at('DEDENT')) this.next();
      return body;
    }

    statement() {
      const t = this.peek();
      const line = t.line;

      if (t.type === 'OP' && t.value === '@') return this.decorated();
      if (this.atKw('def')) return this.funcDef([], line);
      if (this.atKw('class')) return this.classDef([], line);
      if (this.atKw('if')) return this.ifStmt();
      if (this.atKw('while')) return this.whileStmt();
      if (this.atKw('for')) return this.forStmt();
      if (this.atKw('return')) {
        this.next();
        const value = (this.at('NEWLINE') || this.at('EOF')) ? null : this.exprListOrSingle();
        this.expectEol();
        return { kind: 'Return', value, line };
      }
      if (this.atKw('break')) { this.next(); this.expectEol(); return { kind: 'Break', line }; }
      if (this.atKw('continue')) { this.next(); this.expectEol(); return { kind: 'Continue', line }; }
      if (this.atKw('pass')) { this.next(); this.expectEol(); return { kind: 'Pass', line }; }
      if (this.atKw('del')) {
        this.next();
        const target = this.expression();
        this.expectEol();
        return { kind: 'Del', target, line };
      }
      if (this.atKw('import') || this.atKw('from')) return this.importStmt();

      if (t.type === 'KEYWORD' && UNSUPPORTED_KEYWORDS[t.value]) {
        throw new PyError('UnsupportedSyntax',
          `本教学解释器暂不支持「${UNSUPPORTED_KEYWORDS[t.value]}」，` +
          `这段代码请在本机 Python 里运行。`, line);
      }

      return this.exprStatement();
    }

    decorated() {
      const decorators = [];
      while (this.atOp('@')) {
        this.next();
        let name = '';
        while (this.at('NAME')) {
          name += this.next().value;
          if (this.atOp('.')) { this.next(); name += '.'; } else break;
        }
        if (!name) throw new PyError('SyntaxError', '装饰器缺少名称', this.peek().line);
        decorators.push(name);
        this.expectEol();
        this.skipNewlines();
      }
      if (this.atKw('def')) return this.funcDef(decorators, this.peek().line);
      if (this.atKw('class')) return this.classDef(decorators, this.peek().line);
      throw new PyError('UnsupportedSyntax',
        '本解释器只支持 @property / @classmethod / @staticmethod，且只能用在 def 上',
        this.peek().line);
    }

    funcDef(decorators, line) {
      this.expectKw('def');
      const name = this.next().value;
      if (!this.atOp('(')) {
        throw new PyError('SyntaxError', '函数名后面需要括号', line);
      }
      this.next();
      const params = this.paramList();
      this.expectOp(')');

      let returnType = null;
      if (this.atOp('->')) {
        this.next();
        returnType = this.expression();   // 解析但忽略类型标注
      }
      const body = this.parseBlock();
      return {
        kind: 'FunctionDef', name, params, body, decorators,
        isMethod: this.classDepth > 0, line, returnType,
      };
    }

    paramList() {
      const params = [];
      while (!this.atOp(')') && !this.at('EOF')) {
        let star = null;
        if (this.atOp('*')) { this.next(); star = 'args'; }
        else if (this.atOp('**')) { this.next(); star = 'kwargs'; }
        const nameTok = this.next();
        let def = null;
        if (this.atOp('=')) { this.next(); def = this.expression(); }
        params.push({ name: nameTok.value, def, star, line: nameTok.line });
        if (this.atOp(',')) this.next(); else break;
      }
      return params;
    }

    classDef(decorators, line) {
      this.expectKw('class');
      const name = this.next().value;
      const bases = [];
      if (this.atOp('(')) {
        this.next();
        while (!this.atOp(')')) {
          bases.push(this.expression());
          if (this.atOp(',')) this.next(); else break;
        }
        this.expectOp(')');
      }
      this.expectOp(':');
      this.expectEol();
      this.skipNewlines();
      if (!this.at('INDENT')) {
        throw new PyError('IndentationError', '类体需要缩进', line);
      }
      this.next();
      this.classDepth++;
      const body = [];
      this.skipNewlines();
      while (!this.at('DEDENT') && !this.at('EOF')) {
        body.push(this.statement());
        this.skipNewlines();
      }
      this.classDepth--;
      if (this.at('DEDENT')) this.next();
      return { kind: 'ClassDef', name, bases, body, decorators, line };
    }

    ifStmt() {
      const line = this.peek().line;
      const branches = [];
      this.expectKw('if');
      branches.push({ test: this.expression(), body: this.parseBlock() });
      this.skipNewlines();
      while (this.atKw('elif')) {
        this.next();
        branches.push({ test: this.expression(), body: this.parseBlock() });
        this.skipNewlines();
      }
      let orelse = null;
      if (this.atKw('else')) {
        this.next();
        orelse = this.parseBlock();
      }
      return { kind: 'If', branches, orelse, line };
    }

    whileStmt() {
      const line = this.peek().line;
      this.expectKw('while');
      const test = this.expression();
      const body = this.parseBlock();
      return { kind: 'While', test, body, line };
    }

    forStmt() {
      const line = this.peek().line;
      this.expectKw('for');
      const target = this.assignTarget();
      this.expectKw('in');
      const iter = this.exprListOrSingle();
      const body = this.parseBlock();
      return { kind: 'For', target, iter, body, line };
    }

    /**
     * 解析赋值目标：`x` 返回 Name 节点，`x, y` 返回 Tuple 节点。
     * 用通用的后缀表达式解析，这样 `self.a, self.b = ...` 也能支持。
     */
    assignTarget() {
      const line = this.peek().line;
      const first = this.unaryPostfix();
      if (!this.atOp(',')) return first;
      const items = [first];
      while (this.atOp(',')) {
        this.next();
        if (this.at('NEWLINE') || this.at('EOF') || this.atOp('=')) break;
        items.push(this.unaryPostfix());
      }
      return { kind: 'Tuple', items, line };
    }

    importStmt() {
      const line = this.peek().line;
      const spec = [];
      if (this.atKw('from')) {
        this.next();
        let mod = this.next().value;
        while (this.atOp('.')) { this.next(); mod += '.' + this.next().value; }
        this.expectKw('import');
        while (!this.at('NEWLINE') && !this.at('EOF')) {
          const nm = this.next().value;
          let alias = nm;
          if (this.atKw('as')) { this.next(); alias = this.next().value; }
          spec.push({ name: nm, alias });
          if (this.atOp(',')) this.next(); else break;
        }
        this.expectEol();
        return { kind: 'ImportFrom', module: mod, spec, line };
      }
      this.expectKw('import');
      while (!this.at('NEWLINE') && !this.at('EOF')) {
        let mod = this.next().value;
        while (this.atOp('.')) { this.next(); mod += '.' + this.next().value; }
        let alias = mod;
        if (this.atKw('as')) { this.next(); alias = this.next().value; }
        spec.push({ name: mod, alias });
        if (this.atOp(',')) this.next(); else break;
      }
      this.expectEol();
      return { kind: 'Import', spec, line };
    }

    exprStatement() {
      const line = this.peek().line;
      // 赋值目标要用 assignTarget 解析：这样 `lo, hi, avg = ...` 才会被当成元组解包，
      // 而不是把逗号当成表达式的一部分（那是右值才有的语义）。
      const expr = this.assignTarget();

      if (this.atOp('=')) {
        const targets = [expr];
        this.next();
        let value = this.exprListOrSingle();
        while (this.atOp('=')) {
          this.next();
          targets.push(value);
          value = this.exprListOrSingle();
        }
        this.expectEol();
        return { kind: 'Assign', targets, value, line };
      }

      if (this.at('OP') && ['+=', '-=', '*=', '/=', '//=', '%=', '**='].includes(this.peek().value)) {
        const op = this.next().value.slice(0, -1);
        const value = this.expression();
        this.expectEol();
        return { kind: 'AugAssign', target: expr, op, value, line };
      }

      this.expectEol();
      return { kind: 'ExprStmt', expr, line };
    }

    // --- 表达式 ---

    expression() { return this.ternary(); }

    /** 逗号分隔的表达式：单个返回原节点，多个返回 Tuple（Python 的 return a, b 语义） */
    exprListOrSingle() {
      const line = this.peek().line;
      const first = this.expression();
      if (!this.atOp(',')) return first;
      const items = [first];
      while (this.atOp(',')) {
        this.next();
        if (this.at('NEWLINE') || this.at('EOF') || this.atOp(')') ||
            this.atOp(']') || this.atOp('}')) break;
        items.push(this.expression());
      }
      return { kind: 'Tuple', items, line };
    }

    ternary() {
      const test = this.orExpr();
      if (this.atKw('if')) {
        const line = this.peek().line;
        this.next();
        const cond = this.orExpr();
        this.expectKw('else');
        const orelse = this.expression();
        return { kind: 'IfExp', test, cond, orelse, line };
      }
      return test;
    }

    orExpr() {
      let left = this.andExpr();
      while (this.atKw('or')) {
        const line = this.peek().line;
        this.next();
        left = { kind: 'BoolOp', op: 'or', left, right: this.andExpr(), line };
      }
      return left;
    }

    andExpr() {
      let left = this.notExpr();
      while (this.atKw('and')) {
        const line = this.peek().line;
        this.next();
        left = { kind: 'BoolOp', op: 'and', left, right: this.notExpr(), line };
      }
      return left;
    }

    notExpr() {
      if (this.atKw('not')) {
        const line = this.peek().line;
        this.next();
        return { kind: 'UnaryOp', op: 'not', operand: this.notExpr(), line };
      }
      return this.comparison();
    }

    comparison() {
      const first = this.arith();
      const ops = [];
      const rest = [];
      for (;;) {
        const t = this.peek();
        let op = null;
        if (t.type === 'OP' && ['==', '!=', '<', '>', '<=', '>='].includes(t.value)) op = t.value;
        else if (t.type === 'KEYWORD' && t.value === 'in') op = 'in';
        else if (t.type === 'KEYWORD' && t.value === 'not' &&
                 this.peek(1).type === 'KEYWORD' && this.peek(1).value === 'in') {
          op = 'not in';
          this.next();
        } else if (t.type === 'KEYWORD' && t.value === 'is') op = 'is';
        if (!op) break;
        this.next();
        ops.push(op);
        rest.push(this.arith());
      }
      if (ops.length === 0) return first;
      return { kind: 'Compare', first, ops, rest, line: first.line };
    }

    arith() {
      let left = this.term();
      while (this.atOp('+') || this.atOp('-')) {
        const op = this.next().value;
        left = { kind: 'BinOp', op, left, right: this.term(), line: left.line };
      }
      return left;
    }

    term() {
      let left = this.factor();
      while (this.atOp('*') || this.atOp('/') || this.atOp('//') || this.atOp('%')) {
        const op = this.next().value;
        left = { kind: 'BinOp', op, left, right: this.factor(), line: left.line };
      }
      return left;
    }

    factor() {
      const t = this.peek();
      if (t.type === 'OP' && (t.value === '-' || t.value === '+')) {
        this.next();
        return { kind: 'UnaryOp', op: t.value, operand: this.factor(), line: t.line };
      }
      return this.power();
    }

    power() {
      const base = this.unaryPostfix();
      if (this.atOp('**')) {
        this.next();
        return { kind: 'BinOp', op: '**', left: base, right: this.factor(), line: base.line };
      }
      return base;
    }

    unaryPostfix() {
      let expr = this.atom();
      for (;;) {
        if (this.atOp('(')) {
          this.next();
          const args = [];
          const kwargs = [];
          while (!this.atOp(')') && !this.at('EOF')) {
            if (this.at('NAME') && this.peek(1).type === 'OP' && this.peek(1).value === '=') {
              const kw = this.next().value;
              this.next();
              kwargs.push({ name: kw, value: this.expression() });
            } else {
              args.push(this.expression());
            }
            if (this.atOp(',')) this.next(); else break;
          }
          this.expectOp(')');
          expr = { kind: 'Call', func: expr, args, kwargs, line: expr.line };

        } else if (this.atOp('[')) {
          const line = this.peek().line;
          this.next();
          let lower = null, upper = null, step = null, isSlice = false;
          if (!this.atOp(':')) lower = this.expression();
          if (this.atOp(':')) {
            isSlice = true;
            this.next();
            if (!this.atOp(']') && !this.atOp(':')) upper = this.expression();
            if (this.atOp(':')) {
              this.next();
              if (!this.atOp(']')) step = this.expression();
            }
          }
          this.expectOp(']');
          expr = isSlice
            ? { kind: 'Slice', value: expr, lower, upper, step, line }
            : { kind: 'Subscript', value: expr, index: lower, line };

        } else if (this.atOp('.')) {
          this.next();
          const name = this.next().value;
          expr = { kind: 'Attribute', value: expr, name, line: expr.line };
        } else {
          break;
        }
      }
      return expr;
    }

    atom() {
      const t = this.peek();

      if (t.type === 'NUMBER') {
        this.next();
        return { kind: 'Num', raw: t.value, line: t.line };
      }

      if (t.type === 'STRING') {
        this.next();
        const parts = [{ isF: t.isF, raw: t.value }];
        while (this.peek().type === 'STRING') {
          const n = this.next();
          parts.push({ isF: n.isF, raw: n.value });
        }
        return { kind: 'Str', parts, line: t.line };
      }

      if (t.type === 'KEYWORD') {
        if (t.value === 'True') { this.next(); return { kind: 'Const', value: 'True', line: t.line }; }
        if (t.value === 'False') { this.next(); return { kind: 'Const', value: 'False', line: t.line }; }
        if (t.value === 'None') { this.next(); return { kind: 'Const', value: 'None', line: t.line }; }
        if (UNSUPPORTED_KEYWORDS[t.value]) {
          throw new PyError('UnsupportedSyntax',
            `本教学解释器暂不支持「${UNSUPPORTED_KEYWORDS[t.value]}」，请在本机 Python 里运行。`,
            t.line);
        }
        throw new PyError('SyntaxError', `这里不该出现关键字 ${t.value}`, t.line);
      }

      if (t.type === 'NAME') {
        this.next();
        return { kind: 'Name', name: t.value, line: t.line };
      }

      if (t.type === 'OP' && t.value === '(') {
        this.next();
        if (this.atOp(')')) { this.next(); return { kind: 'Tuple', items: [], line: t.line }; }
        const first = this.expression();
        if (this.atOp(',')) {
          const items = [first];
          while (this.atOp(',')) {
            this.next();
            if (this.atOp(')')) break;
            items.push(this.expression());
          }
          this.expectOp(')');
          return { kind: 'Tuple', items, line: t.line };
        }
        this.expectOp(')');
        return first;
      }

      if (t.type === 'OP' && t.value === '[') {
        this.next();
        const items = [];
        while (!this.atOp(']') && !this.at('EOF')) {
          items.push(this.expression());
          if (this.atOp(',')) this.next(); else break;
        }
        this.expectOp(']');
        return { kind: 'List', items, line: t.line };
      }

      if (t.type === 'OP' && t.value === '{') {
        this.next();
        const entries = [];
        while (!this.atOp('}') && !this.at('EOF')) {
          const key = this.expression();
          this.expectOp(':');
          const value = this.expression();
          entries.push({ key, value });
          if (this.atOp(',')) this.next(); else break;
        }
        this.expectOp('}');
        return { kind: 'Dict', entries, line: t.line };
      }

      throw new PyError('SyntaxError',
        `表达式不完整，这里出现了「${this.describe(t)}」`, t.line);
    }
  }

  // ==========================================================================
  // 3. 运行时对象模型
  // ==========================================================================

  const PY_INT = 'int', PY_FLOAT = 'float', PY_STR = 'str', PY_BOOL = 'bool',
        PY_NONE = 'none', PY_LIST = 'list', PY_DICT = 'dict', PY_TUPLE = 'tuple',
        PY_RANGE = 'range', PY_MODULE = 'module', PY_FUNC = 'func';

  const PNone = { t: PY_NONE };
  const PTrue = { t: PY_BOOL, v: true };
  const PFalse = { t: PY_BOOL, v: false };

  const pInt = v => ({ t: PY_INT, v });
  const pFloat = v => ({ t: PY_FLOAT, v });
  const pStr = v => ({ t: PY_STR, v });
  const pBool = v => (v ? PTrue : PFalse);
  const pList = items => ({ t: PY_LIST, v: items });
  const pTuple = items => ({ t: PY_TUPLE, v: items });
  const pDict = entries => ({ t: PY_DICT, v: entries });

  function typeName(v) {
    switch (v.t) {
      case PY_INT: return 'int';
      case PY_FLOAT: return 'float';
      case PY_STR: return 'str';
      case PY_BOOL: return 'bool';
      case PY_NONE: return 'NoneType';
      case PY_LIST: return 'list';
      case PY_DICT: return 'dict';
      case PY_TUPLE: return 'tuple';
      case PY_RANGE: return 'range';
      case PY_MODULE: return 'module';
      case PY_FUNC: return v.isClass ? 'type' : 'function';
      case 'object': return v.cls ? v.cls.name : 'object';
      default: return 'object';
    }
  }

  function isClassObj(v) { return !!(v && v.t === PY_FUNC && v.isClass); }
  // 枚举成员是 cls 为 null 的纯对象，但它同样有属性表，必须按实例对待
  function isInstance(v) {
    return !!(v && v.t === 'object' && (v.cls || v.isEnumMember));
  }
  function num(v) {
    if (v.t === PY_BOOL) return v.v ? 1 : 0;
    return v.v;
  }
  function isBig(v) { return typeof v === 'bigint'; }
  function isNumeric(v) { return v.t === PY_INT || v.t === PY_FLOAT || v.t === PY_BOOL; }

  /** 把两个数值提升到同一域上比较：用到 BigInt 就全程 BigInt */
  function numericPair(a, b) {
    const x = num(a), y = num(b);
    if (isBig(x) || isBig(y)) {
      return [isBig(x) ? x : BigInt(x), isBig(y) ? y : BigInt(y)];
    }
    return [x, y];
  }

  function numericEquals(a, b) {
    const [x, y] = numericPair(a, b);
    return x === y;
  }

  function numericCompare(a, b) {
    const [x, y] = numericPair(a, b);
    return x === y ? 0 : (x < y ? -1 : 1);
  }

  function truthy(v) {
    switch (v.t) {
      case PY_BOOL: return v.v;
      case PY_NONE: return false;
      case PY_INT: case PY_FLOAT: return v.v !== 0;
      case PY_STR: return v.v.length > 0;
      case PY_LIST: case PY_TUPLE: return v.v.length > 0;
      case PY_DICT: return v.v.length > 0;
      case PY_RANGE: return v.len > 0;
      default: return true;
    }
  }

  function pyEquals(a, b) {
    if (isNumeric(a) && isNumeric(b)) return numericEquals(a, b);
    if (a.t !== b.t) return a.t === PY_NONE && b.t === PY_NONE;
    switch (a.t) {
      case PY_NONE: return true;
      case PY_STR: return a.v === b.v;
      case PY_LIST: case PY_TUPLE:
        return a.v.length === b.v.length && a.v.every((x, i) => pyEquals(x, b.v[i]));
      case PY_DICT:
        if (a.v.length !== b.v.length) return false;
        return a.v.every(([k, v]) => {
          const other = dictGetEntry(b, k);
          return other && pyEquals(v, other[1]);
        });
      default: return a === b;
    }
  }

  let idCounter = 0;
  const idMap = new WeakMap();
  function objectId(o) {
    if (!idMap.has(o)) idMap.set(o, ++idCounter);
    return idMap.get(o);
  }

  function dictKeyString(k) {
    if (k.t === PY_STR) return 's:' + k.v;
    if (isNumeric(k)) return 'n:' + String(num(k));
    if (k.t === PY_NONE) return 'none:';
    if (k.t === PY_TUPLE) return 't:' + k.v.map(dictKeyString).join('|');
    return 'o:' + objectId(k);
  }

  function dictGetEntry(d, key) {
    const k = dictKeyString(key);
    return d.v.find(([ek]) => dictKeyString(ek) === k);
  }

  function dictSet(d, key, value) {
    const entry = dictGetEntry(d, key);
    if (entry) entry[1] = value;
    else d.v.push([key, value]);
  }

  function dictDelete(d, key) {
    const k = dictKeyString(key);
    const i = d.v.findIndex(([ek]) => dictKeyString(ek) === k);
    if (i < 0) return false;
    d.v.splice(i, 1);
    return true;
  }

  function pyRepr(v, seen) {
    seen = seen || new Set();
    switch (v.t) {
      case PY_NONE: return 'None';
      case PY_BOOL: return v.v ? 'True' : 'False';
      case PY_INT: return isBig(v.v) ? v.v.toString() : String(v.v);
      case PY_FLOAT: {
        // 兜底：万一有 BigInt 落进 float 分支，也要能打印出来
        if (isBig(v.v)) return v.v.toString();
        if (Number.isInteger(v.v) && Math.abs(v.v) < 1e16) return v.v.toFixed(1);
        return String(v.v);
      }
      case PY_STR: {
        const escaped = v.v.replace(/\\/g, '\\\\').replace(/\n/g, '\\n').replace(/\t/g, '\\t');
        const q = escaped.includes("'") && !escaped.includes('"') ? '"' : "'";
        return q + escaped.replace(new RegExp(q, 'g'), '\\' + q) + q;
      }
      case PY_LIST: case PY_TUPLE: {
        if (seen.has(v)) return v.t === PY_TUPLE ? '(...)' : '[...]';
        seen.add(v);
        const inner = v.v.map(x => pyRepr(x, seen)).join(', ');
        seen.delete(v);
        if (v.t === PY_TUPLE) return v.v.length === 1 ? `(${inner},)` : `(${inner})`;
        return `[${inner}]`;
      }
      case PY_DICT: {
        if (seen.has(v)) return '{...}';
        seen.add(v);
        const inner = v.v.map(([k, val]) => `${pyRepr(k, seen)}: ${pyRepr(val, seen)}`).join(', ');
        seen.delete(v);
        return `{${inner}}`;
      }
      case PY_RANGE:
        return v.step === 1
          ? `range(${v.start}, ${v.stop})`
          : `range(${v.start}, ${v.stop}, ${v.step})`;
      case PY_MODULE: return `<module '${v.name}'>`;
      case PY_FUNC: return v.isClass ? `<class '${v.name}'>` : `<function ${v.name}>`;
      default: {
        // 枚举成员：显示成 Type.MEMBER（Python 3.11+ 的行为）
        if (v.isEnumMember) return `${v.enumType}.${v.memberName}`;
        if (isInstance(v)) {
          const cls = v.cls;
          if (!v.__inRepr) {
            const dunder = cls.methods['__repr__'] || cls.methods['__str__'];
            if (dunder) {
              v.__inRepr = true;
              try {
                const r = dunder(v);
                return r.t === PY_STR ? r.v : pyStr(r);
              } catch (e) {
                // 退化为默认表示
              } finally {
                v.__inRepr = false;
              }
            }
          }
          return `<${cls.name} object>`;
        }
        return String(v);
      }
    }
  }

  function pyStr(v) {
    if (v.t === PY_STR) return v.v;
    if (v.t === PY_NONE) return 'None';
    if (v.t === PY_BOOL) return v.v ? 'True' : 'False';
    if (v.t === PY_INT || v.t === PY_FLOAT) return pyRepr(v);
    if (v.isEnumMember) return `${v.enumType}.${v.memberName}`;
    if (isInstance(v) && v.cls.methods['__str__']) {
      const r = v.cls.methods['__str__'](v);
      return r.t === PY_STR ? r.v : pyStr(r);
    }
    return pyRepr(v);
  }

  function makeRange(start, stop, step, line) {
    if (step === 0) throw new PyError('ValueError', 'range() 的步长不能为 0', line);
    const len = step > 0
      ? Math.max(0, Math.ceil((stop - start) / step))
      : Math.max(0, Math.ceil((start - stop) / -step));
    return { t: PY_RANGE, start, stop, step, len };
  }

  function rangeContains(r, value) {
    if (r.step > 0) return value >= r.start && value < r.stop && (value - r.start) % r.step === 0;
    return value <= r.start && value > r.stop && (r.start - value) % (-r.step) === 0;
  }

  function trimChars(s, chars) {
    let start = 0, end = s.length;
    while (start < end && chars.includes(s[start])) start++;
    while (end > start && chars.includes(s[end - 1])) end--;
    return s.slice(start, end);
  }

  /**
   * 精确整数快速幂。
   *
   * Python 的整数没有上限，而 JS 的 Number 只精确到 2^53。因此这里的策略是：
   * 结果能用 Number 精确表示就转回 Number，超出范围就保留 BigInt——
   * 否则 2**62 会被静默算成 4611686018427388000（差 96）。
   */
  function intPow(base, exp) {
    let b = typeof base === 'bigint' ? base : BigInt(base);
    if (b === 0n || b === 1n) return Number(b);
    if (b === -1n) return Number(exp % 2 === 0 ? 1 : -1);
    let e = BigInt(exp);
    if (e < 0n) return 1 / Number(b);      // 负指数在 Python 里返回浮点
    let result = 1n;
    while (e > 0n) {
      if (e & 1n) result *= b;
      b *= b;
      e >>= 1n;
    }
    return narrow(result);
  }

  /** BigInt 能安全装进 Number 就收窄，否则原样保留 */
  function narrow(v) {
    if (typeof v !== 'bigint') return v;
    return (v <= 9007199254740991n && v >= -9007199254740991n) ? Number(v) : v;
  }

  /** 把运算结果收窄成 int 值（BigInt 或 Number） */
  function intResult(v) {
    const n = narrow(v);
    if (typeof n !== 'number') return pInt(n);
    if (!Number.isFinite(n)) throw new PyError('OverflowError', '整数运算结果超出可表示范围');
    return pInt(n);
  }

  /** 读取一个整数值，结果为 BigInt 或 Number */
  function intValue(v) { return typeof v.v === 'bigint' ? v.v : v.v; }

  /** 两个整数一起运算时，只要有一边是 BigInt，就把另一边也提升为 BigInt */
  function promoteInts(a, b) {
    const av = a.v, bv = b.v;
    if (typeof av === 'bigint' || typeof bv === 'bigint') {
      return [typeof av === 'bigint' ? av : BigInt(av),
              typeof bv === 'bigint' ? bv : BigInt(bv)];
    }
    return [av, bv];
  }

  // ==========================================================================
  // 4. 解释器
  // ==========================================================================

  class ReturnSignal { constructor(v) { this.value = v; } }
  class BreakSignal {}
  class ContinueSignal {}

  class Environment {
    constructor(parent = null) {
      this.vars = new Map();
      this.parent = parent;
      this.isModule = parent === null;
    }
    has(name) { return this.vars.has(name); }
    lookup(name) {
      let env = this;
      while (env) {
        if (env.vars.has(name)) return env;
        if (env.isModule) break;
        env = env.parent;
      }
      return null;
    }
    get(name, line) {
      const env = this.lookup(name);
      if (!env) throw new PyError('NameError', `name '${name}' is not defined`, line);
      return env.vars.get(name);
    }
    declare(name, value) { this.vars.set(name, value); }
  }

  class PetPy {
    constructor(options = {}) {
      this.maxSteps = options.maxSteps || 5_000_000;
      this.maxOutputLines = options.maxOutputLines || 2000;
      this.maxMs = options.maxMs || 4000;
    }

    /**
     * 执行一段 Python 代码。
     * @returns {Promise<{output:string[], error:?{kind,message,line}}>}
     */
    async run(code, opts = {}) {
      const output = [];
      const emit = (text) => {
        if (output.length >= this.maxOutputLines) {
          if (output.length === this.maxOutputLines) {
            output.push(`... 输出超过 ${this.maxOutputLines} 行，已截断`);
          }
          return;
        }
        output.push(text);
        if (opts.onOutput) opts.onOutput(text);
      };

      this.emit = emit;
      this.steps = 0;
      this.startTime = Date.now();

      try {
        const ast = new Parser(lex(code)).parseProgram();
        const env = new Environment(null);
        this.modules = {};
        this.installModules(env);
        this.installBuiltins(env);
        this.execBlock(ast.body, env);
        return { output, error: null };
      } catch (e) {
        if (e instanceof ReturnSignal) {
          return { output, error: { kind: 'SyntaxError', message: "'return' outside function", line: null } };
        }
        if (e instanceof PyError) {
          return {
            output,
            error: {
              kind: e.kind, message: e.pyMessage, line: e.line ?? null,
              stack: e.stack,          // 便于开发期定位，界面不展示
            },
          };
        }
        return {
          output,
          error: { kind: 'InternalError', message: String((e && e.message) || e), line: null },
        };
      }
    }

    step(line) {
      this.steps++;
      if (this.steps > this.maxSteps) {
        throw new PyError('TimeoutError', '代码执行步数过多（可能有死循环），已中止', line);
      }
      if ((this.steps & 0x3FFF) === 0 && Date.now() - this.startTime > this.maxMs) {
        throw new PyError('TimeoutError',
          `代码执行超过 ${Math.round(this.maxMs / 1000)} 秒，已中止（检查是否有死循环）`, line);
      }
    }

    // --- 语句执行 ---

    execBlock(stmts, env) {
      for (const stmt of stmts) this.execStmt(stmt, env);
    }

    execStmt(node, env) {
      this.step(node.line);
      switch (node.kind) {
        case 'ExprStmt':
          this.evaluate(node.expr, env);
          return;
        case 'Assign': {
          const value = this.evaluate(node.value, env);
          for (const target of node.targets) this.assign(target, value, env);
          return;
        }
        case 'AugAssign': {
          const cur = this.evaluate(node.target, env);
          const rhs = this.evaluate(node.value, env);
          this.assign(node.target, this.binOp(node.op, cur, rhs, node.line), env);
          return;
        }
        case 'If': {
          // Python 的 if/for/while 不创建新作用域：块内的赋值会留在当前作用域
          // （只有函数和类才开新作用域）。所以这里必须复用同一个 env，
          // 否则 `if c: x = 1` 走出块之后 x 就没了。
          for (const br of node.branches) {
            if (truthy(this.evaluate(br.test, env))) {
              this.execBlock(br.body, env);
              return;
            }
          }
          if (node.orelse) this.execBlock(node.orelse, env);
          return;
        }
        case 'While': {
          while (truthy(this.evaluate(node.test, env))) {
            this.step(node.line);
            try {
              this.execBlock(node.body, env);
            } catch (e) {
              if (e instanceof BreakSignal) break;
              if (e instanceof ContinueSignal) continue;
              throw e;
            }
          }
          return;
        }
        case 'For': {
          const iterable = this.evaluate(node.iter, env);
          const items = this.iterableItems(iterable, node.line);
          for (const item of items) {
            this.step(node.line);
            this.assign(node.target, item, env);
            try {
              this.execBlock(node.body, env);
            } catch (e) {
              if (e instanceof BreakSignal) break;
              if (e instanceof ContinueSignal) continue;
              throw e;
            }
          }
          return;
        }
        case 'Return': {
          const value = node.value ? this.evaluate(node.value, env) : PNone;
          throw new ReturnSignal(value);
        }
        case 'Break': throw new BreakSignal();
        case 'Continue': throw new ContinueSignal();
        case 'Pass': return;
        case 'Del': {
          if (node.target.kind === 'Name') {
            const target = env.lookup(node.target.name);
            if (target) target.vars.delete(node.target.name);
            return;
          }
          if (node.target.kind === 'Subscript') {
            const obj = this.evaluate(node.target.value, env);
            const idx = this.evaluate(node.target.index, env);
            if (obj.t === PY_LIST) {
              obj.v.splice(this.normalizeIndex(idx, obj.v.length, node.line), 1);
              return;
            }
            if (obj.t === PY_DICT) {
              if (!dictDelete(obj, idx)) throw new PyError('KeyError', pyRepr(idx), node.line);
              return;
            }
          }
          throw new PyError('TypeError', 'del 只支持变量、列表元素和字典键', node.line);
        }
        case 'Import': {
          for (const { name, alias } of node.spec) {
            env.declare(alias, this.getModule(name, node.line));
          }
          return;
        }
        case 'ImportFrom': {
          const mod = this.getModule(node.module, node.line);
          for (const { name, alias } of node.spec) {
            const member = mod.members[name];
            if (member === undefined) {
              throw new PyError('ImportError',
                `cannot import name '${name}' from '${node.module}'`, node.line);
            }
            env.declare(alias, member);
          }
          return;
        }
        case 'FunctionDef': {
          const fn = this.makeFunction(node, env);
          if (node.decorators.includes('staticmethod')) fn.isStatic = true;
          if (node.decorators.includes('classmethod')) fn.isClassMethod = true;
          const holder = env.vars.get('__class_build__');
          if (holder && node.isMethod) {
            if (node.decorators.includes('property')) holder.properties[node.name] = fn;
            else holder.methods[node.name] = fn;
          } else {
            env.declare(node.name, fn);
          }
          return;
        }
        case 'ClassDef': return this.execClassDef(node, env);
        default:
          throw new PyError('InternalError', `未实现的语句类型 ${node.kind}`, node.line);
      }
    }

    unpackError(v, line) {
      throw new PyError('TypeError',
        `cannot unpack non-sequence ${typeName(v)} object`, line);
    }

    execClassDef(node, env) {
      const bases = node.bases.map(b => this.evaluate(b, env));
      const parent = bases.find(isClassObj) || null;
      if (bases.length > 1) {
        throw new PyError('UnsupportedSyntax', '本教学解释器暂不支持多重继承', node.line);
      }

      // `class Color(Enum): RED = 1` —— 继承 Enum 的类，类体里的赋值是枚举成员而不是类属性
      if (bases.some(b => b && b.isEnumFactory)) {
        return this.execEnumClass(node, env);
      }

      const methods = Object.create(parent ? parent.methods : null);
      const properties = Object.create(parent ? parent.properties : null);
      const classAttrs = new Map(parent ? parent.classAttrs : null);

      // 类对象本身就是一个函数：调用它即构造实例。
      // 这样 evalCall 不需要为「类」开特例，typeof 检查也能自然通过。
      const self = this;
      const cls = function (...args) {
        return self.instantiate(cls, args, node.line);
      };
      tagFunction(cls, {
        t: PY_FUNC,            // 必须有：isClassObj() / typeName() 都靠它识别类对象
        __pyfunc__: true,
        isClass: true,
        name: node.name,
        methods,
        properties,
        classAttrs,
        parent,
        bases,
      });

      const classEnv = new Environment(env);
      classEnv.declare('__class_build__', { methods, properties });
      this.execBlock(node.body, classEnv);

      for (const [k, v] of classEnv.vars) {
        if (k !== '__class_build__' && !methods[k] && !properties[k]) classAttrs.set(k, v);
      }

      env.declare(node.name, cls);
    }

    /**
     * 执行一个枚举类体：`IDLE = 1` 这种赋值产生的是枚举成员，
     * 成员带有 .name 和 .value 两个属性。
     */
    execEnumClass(node, env) {
      const members = {};
      for (const stmt of node.body) {
        if (stmt.kind === 'Assign' && stmt.targets.length === 1 &&
            stmt.targets[0].kind === 'Name') {
          members[stmt.targets[0].name] = this.evaluate(stmt.value, env);
        } else if (stmt.kind !== 'Pass') {
          throw new PyError('UnsupportedSyntax',
            '本教学解释器的枚举类只支持 `名称 = 值` 形式，不支持在枚举类里定义方法',
            stmt.line);
        }
      }

      const typeNameStr = node.name;
      const cls = function () {
        throw new PyError('TypeError', `枚举类 ${typeNameStr} 不能被实例化`, node.line);
      };
      tagFunction(cls, {
        t: PY_FUNC, __pyfunc__: true, isClass: true, isEnum: true,
        name: typeNameStr, methods: {}, properties: {},
        classAttrs: new Map(), parent: null, bases: [],
      });

      for (const [memberName, memberValue] of Object.entries(members)) {
        const member = { t: 'object', cls: null, attrs: new Map(), isEnumMember: true };
        member.enumType = typeNameStr;
        member.memberName = memberName;
        member.attrs.set('name', pStr(memberName));
        member.attrs.set('value', memberValue);

        // __repr__ / __str__ 都返回 Type.MEMBER，与 Python 3.11+ 的 Enum 显示一致
        const dunder = () => pStr(`${typeNameStr}.${memberName}`);
        cls.methods['__repr__'] = tagFunction(dunder, { __pyfunc__: true, name: '__repr__' });
        cls.methods['__str__'] = cls.methods['__repr__'];

        cls.classAttrs.set(memberName, member);
      }

      env.declare(node.name, cls);
    }

    makeFunction(node, closure) {
      const self = this;
      const nodeName = node.name;
      const fn = function (...rawArgs) {
        const local = new Environment(closure);
        let positional = rawArgs;
        const kwargs = {};

        if (positional.length &&
            positional[positional.length - 1] &&
            positional[positional.length - 1].__pykwargs__) {
          Object.assign(kwargs, positional[positional.length - 1].__pykwargs__);
          positional = positional.slice(0, -1);
        }

        let pi = 0;
        let varargsName = null;
        let kwargsName = null;
        for (const p of node.params) {
          if (p.star === 'args') { varargsName = p.name; continue; }
          if (p.star === 'kwargs') { kwargsName = p.name; continue; }
          if (pi < positional.length) {
            local.declare(p.name, positional[pi++]);
          } else if (Object.prototype.hasOwnProperty.call(kwargs, p.name)) {
            local.declare(p.name, kwargs[p.name]);
            delete kwargs[p.name];
          } else if (p.def) {
            local.declare(p.name, self.evaluate(p.def, closure));
          } else {
            throw new PyError('TypeError',
              `${nodeName}() missing 1 required positional argument: '${p.name}'`, node.line);
          }
        }
        if (varargsName) local.declare(varargsName, pTuple(positional.slice(pi)));
        if (kwargsName) {
          local.declare(kwargsName,
            pDict(Object.entries(kwargs).map(([k, v]) => [pStr(k), v])));
        }
        if (pi < positional.length && !varargsName) {
          throw new PyError('TypeError',
            `${nodeName}() takes ${node.params.filter(p => !p.star).length} positional ` +
            `argument(s) but ${positional.length} were given`, node.line);
        }

        try {
          self.execBlock(node.body, local);
        } catch (e) {
          if (e instanceof ReturnSignal) return e.value;
          if (e instanceof BreakSignal || e instanceof ContinueSignal) {
            throw new PyError('SyntaxError', "'break'/'continue' outside loop", node.line);
          }
          throw e;
        }
        return PNone;
      };
      tagFunction(fn, { __pyfunc__: true, name: nodeName, node });
      return fn;
    }

    // --- 赋值 ---

    assign(target, value, env) {
      switch (target.kind) {
        case 'Name': {
          const existing = env.lookup(target.name);
          if (existing) existing.vars.set(target.name, value);
          else env.declare(target.name, value);
          return;
        }
        case 'Attribute':
          this.setAttribute(this.evaluate(target.value, env), target.name, value, target.line);
          return;
        case 'Subscript': {
          const obj = this.evaluate(target.value, env);
          const idx = this.evaluate(target.index, env);
          if (obj.t === PY_LIST) {
            obj.v[this.normalizeIndex(idx, obj.v.length, target.line)] = value;
            return;
          }
          if (obj.t === PY_DICT) { dictSet(obj, idx, value); return; }
          throw new PyError('TypeError',
            `'${typeName(obj)}' object does not support item assignment`, target.line);
        }
        case 'Tuple': {
          const parts = (value.t === PY_TUPLE || value.t === PY_LIST)
            ? value.v : this.unpackError(value, target.line);
          target.items.forEach((sub, i) => {
            if (i < parts.length) this.assign(sub, parts[i], env);
          });
          return;
        }
        default:
          throw new PyError('SyntaxError', '赋值号左边不是合法的目标', target.line);
      }
    }

    setAttribute(obj, name, value, line) {
      if (obj.t === PY_MODULE) { obj.members[name] = value; return; }
      if (isInstance(obj)) { obj.attrs.set(name, value); return; }
      if (isClassObj(obj)) {
        obj.classAttrs.set(name, value);
        return;
      }
      throw new PyError('AttributeError',
        `'${typeName(obj)}' object has no attribute '${name}'`, line);
    }

    // --- 表达式求值 ---

    evaluate(node, env) {
      this.step(node.line);
      switch (node.kind) {
        case 'Num': {
          const raw = node.raw;
          if (/^0[xX]/.test(raw)) return pInt(parseInt(raw, 16));
          if (/[.eE]/.test(raw)) return pFloat(parseFloat(raw));
          return pInt(parseInt(raw, 10));
        }
        case 'Str': return this.evalString(node, env);
        case 'Const':
          if (node.value === 'True') return PTrue;
          if (node.value === 'False') return PFalse;
          return PNone;
        case 'Name': return env.get(node.name, node.line);
        case 'Tuple': return pTuple(node.items.map(i => this.evaluate(i, env)));
        case 'List': return pList(node.items.map(i => this.evaluate(i, env)));
        case 'Dict': {
          const d = pDict([]);
          for (const { key, value } of node.entries) {
            dictSet(d, this.evaluate(key, env), this.evaluate(value, env));
          }
          return d;
        }
        case 'BinOp':
          return this.binOp(node.op, this.evaluate(node.left, env),
            this.evaluate(node.right, env), node.line);
        case 'UnaryOp': {
          const v = this.evaluate(node.operand, env);
          if (node.op === 'not') return pBool(!truthy(v));
          if (node.op === '-') {
            if (isNumeric(v)) return { t: v.t === PY_BOOL ? PY_INT : v.t, v: -num(v) };
            throw new PyError('TypeError', `bad operand type for unary -: '${typeName(v)}'`, node.line);
          }
          if (isNumeric(v)) return v;
          throw new PyError('TypeError', `bad operand type for unary +: '${typeName(v)}'`, node.line);
        }
        case 'BoolOp': {
          const left = this.evaluate(node.left, env);
          if (node.op === 'and') return truthy(left) ? this.evaluate(node.right, env) : left;
          return truthy(left) ? left : this.evaluate(node.right, env);
        }
        case 'Compare': {
          let left = this.evaluate(node.first, env);
          for (let i = 0; i < node.ops.length; i++) {
            const right = this.evaluate(node.rest[i], env);
            if (!this.compareOne(node.ops[i], left, right, node.line)) return PFalse;
            left = right;
          }
          return PTrue;
        }
        case 'IfExp':
          return truthy(this.evaluate(node.cond, env))
            ? this.evaluate(node.test, env)
            : this.evaluate(node.orelse, env);
        case 'Attribute':
          return this.getAttribute(this.evaluate(node.value, env), node.name, node.line);
        case 'Subscript':
          return this.subscript(this.evaluate(node.value, env),
            this.evaluate(node.index, env), node.line);
        case 'Slice': {
          const obj = this.evaluate(node.value, env);
          return this.slice(obj,
            node.lower ? this.evaluate(node.lower, env) : null,
            node.upper ? this.evaluate(node.upper, env) : null,
            node.step ? this.evaluate(node.step, env) : null,
            node.line);
        }
        case 'Call': return this.evalCall(node, env);
        default:
          throw new PyError('InternalError', `未实现的表达式类型 ${node.kind}`, node.line);
      }
    }

    evalString(node, env) {
      let result = '';
      for (const part of node.parts) {
        result += part.isF ? this.evalFString(part.raw, env, node.line) : part.raw;
      }
      return pStr(result);
    }

    evalFString(template, env, line) {
      let out = '';
      let i = 0;
      while (i < template.length) {
        const ch = template[i];
        if (ch === '{' && template[i + 1] === '{') { out += '{'; i += 2; continue; }
        if (ch === '}' && template[i + 1] === '}') { out += '}'; i += 2; continue; }
        if (ch !== '{') { out += ch; i++; continue; }

        let depth = 1;
        let j = i + 1;
        let inner = '';
        while (j < template.length) {
          if (template[j] === '{') depth++;
          else if (template[j] === '}') {
            depth--;
            if (depth === 0) break;
          }
          inner += template[j];
          j++;
        }
        if (depth !== 0) throw new PyError('SyntaxError', 'f-string 里的 { 没有配对', line);
        i = j + 1;

        let exprSrc = inner;
        const bangIdx = exprSrc.indexOf('!');
        const colonIdx = exprSrc.indexOf(':');
        let conversion = null;
        let cut = exprSrc.length;
        if (bangIdx >= 0 && (colonIdx < 0 || bangIdx < colonIdx)) {
          conversion = exprSrc[bangIdx + 1];
          cut = bangIdx;
        } else if (colonIdx >= 0) {
          cut = colonIdx;
        }
        exprSrc = exprSrc.slice(0, cut).trim();
        if (!exprSrc) throw new PyError('SyntaxError', 'f-string 里的 {} 是空的', line);

        // 内部表达式是独立解析的，注意 lex() 会在开头补一个 NEWLINE，必须先跳掉
        const subParser = new Parser(lex(exprSrc));
        subParser.skipNewlines();
        const value = this.evaluate(subParser.expression(), env);
        out += conversion === 'r' ? pyRepr(value) : pyStr(value);
      }
      return out;
    }

    getAttribute(obj, name, line) {
      if (obj.t === PY_MODULE) {
        const member = obj.members[name];
        if (member === undefined) {
          throw new PyError('AttributeError', `module '${obj.name}' has no attribute '${name}'`, line);
        }
        return member;
      }
      if (isClassObj(obj)) {
        // 顺序很重要：类属性优先于方法名之外的一切，
        // 且这里不能用 `obj.properties[name]` 做真值判断——空对象永远为真，
        // 写反了会直接吞掉整个类属性查找。
        if (obj.classAttrs.has(name)) return obj.classAttrs.get(name);
        if (obj.methods[name]) {
          const m = obj.methods[name];
          return m.isClassMethod ? m(obj) : m;
        }
        if (obj.properties[name]) return obj.properties[name];
        throw new PyError('AttributeError',
          `type object '${obj.name}' has no attribute '${name}'`, line);
      }
      if (isInstance(obj)) {
        if (obj.attrs.has(name)) return obj.attrs.get(name);
        const cls = obj.cls;
        if (!cls) {
          throw new PyError('AttributeError',
            `'${typeName(obj)}' object has no attribute '${name}'`, line);
        }
        if (cls.properties[name]) return cls.properties[name](obj);
        if (cls.classAttrs.has(name)) return cls.classAttrs.get(name);
        if (cls.methods[name]) return this.bindMethod(cls.methods[name], obj);
        throw new PyError('AttributeError',
          `'${cls.name}' object has no attribute '${name}'`, line);
      }
      return this.builtinAttribute(obj, name, line);
    }

    hasAttribute(obj, name) {
      try {
        this.getAttribute(obj, name, null);
        return true;
      } catch (e) {
        return false;
      }
    }

    bindMethod(method, instance) {
      const wrapper = (...args) => method(instance, ...args);
      return tagFunction(wrapper, { __pyfunc__: true, name: method.name });
    }

    builtinAttribute(obj, name, line) {
      const self = this;

      const listMethods = {
        append: (o, a) => { o.v.push(a[0]); return PNone; },
        extend: (o, a) => { o.v.push(...self.iterableItems(a[0], line)); return PNone; },
        insert: (o, a) => { o.v.splice(self.normalizeIndex(a[0], o.v.length, line, true), 0, a[1]); return PNone; },
        pop: (o, a) => {
          if (!o.v.length) throw new PyError('IndexError', 'pop from empty list', line);
          const i = a.length ? self.normalizeIndex(a[0], o.v.length, line) : o.v.length - 1;
          return o.v.splice(i, 1)[0];
        },
        remove: (o, a) => {
          const i = o.v.findIndex(x => pyEquals(x, a[0]));
          if (i < 0) throw new PyError('ValueError', 'list.remove(x): x not in list', line);
          o.v.splice(i, 1);
          return PNone;
        },
        index: (o, a) => {
          const i = o.v.findIndex(x => pyEquals(x, a[0]));
          if (i < 0) throw new PyError('ValueError', `${pyRepr(a[0])} is not in list`, line);
          return pInt(i);
        },
        count: (o, a) => pInt(o.v.filter(x => pyEquals(x, a[0])).length),
        sort: (o, a) => {
          const reverse = a.length > 0 && truthy(a[0]);
          o.v.sort((x, y) => self.pyCompare(x, y, line) * (reverse ? -1 : 1));
          return PNone;
        },
        reverse: (o) => { o.v.reverse(); return PNone; },
        copy: (o) => pList(o.v.slice()),
        clear: (o) => { o.v.length = 0; return PNone; },
      };

      const dictMethods = {
        keys: (o) => pList(o.v.map(([k]) => k)),
        values: (o) => pList(o.v.map(([, v]) => v)),
        items: (o) => pList(o.v.map(([k, v]) => pTuple([k, v]))),
        get: (o, a) => {
          const e = dictGetEntry(o, a[0]);
          return e ? e[1] : (a[1] !== undefined ? a[1] : PNone);
        },
        pop: (o, a) => {
          const e = dictGetEntry(o, a[0]);
          if (!e) {
            if (a[1] !== undefined) return a[1];
            throw new PyError('KeyError', pyRepr(a[0]), line);
          }
          dictDelete(o, a[0]);
          return e[1];
        },
        update: (o, a) => {
          if (a[0].t === PY_DICT) a[0].v.forEach(([k, v]) => dictSet(o, k, v));
          return PNone;
        },
        setdefault: (o, a) => {
          const e = dictGetEntry(o, a[0]);
          if (e) return e[1];
          const dflt = a[1] !== undefined ? a[1] : PNone;
          dictSet(o, a[0], dflt);
          return dflt;
        },
        clear: (o) => { o.v.length = 0; return PNone; },
        copy: (o) => pDict(o.v.map(([k, v]) => [k, v])),
      };

      const strMethods = {
        upper: o => pStr(o.v.toUpperCase()),
        lower: o => pStr(o.v.toLowerCase()),
        strip: (o, a) => pStr(a.length ? trimChars(o.v, a[0].v) : o.v.trim()),
        lstrip: o => pStr(o.v.replace(/^\s+/, '')),
        rstrip: o => pStr(o.v.replace(/\s+$/, '')),
        split: (o, a) => (a.length
          ? pList(o.v.split(a[0].v).map(pStr))
          : pList(o.v.split(/\s+/).filter(x => x !== '').map(pStr))),
        join: (o, a) => pStr(self.iterableItems(a[0], line)
          .map(x => (x.t === PY_STR ? x.v : pyStr(x))).join(o.v)),
        replace: (o, a) => pStr(o.v.split(a[0].v).join(a[1].v)),
        startswith: (o, a) => pBool(o.v.startsWith(a[0].v)),
        endswith: (o, a) => pBool(o.v.endsWith(a[0].v)),
        find: (o, a) => pInt(o.v.indexOf(a[0].v)),
        count: (o, a) => pInt(a[0].v === '' ? o.v.length + 1 : o.v.split(a[0].v).length - 1),
        format: (o, a) => {
          let idx = 0;
          return pStr(o.v.replace(/\{\}/g, () => (idx < a.length ? pyStr(a[idx++]) : '{}')));
        },
        isdigit: o => pBool(/^[0-9]+$/.test(o.v)),
        isalpha: o => pBool(/^[A-Za-z]+$/.test(o.v)),
        zfill: (o, a) => pStr(o.v.padStart(num(a[0]), '0')),
        capitalize: o => pStr(o.v.charAt(0).toUpperCase() + o.v.slice(1).toLowerCase()),
        title: o => pStr(o.v.replace(/\w\S*/g, t => t.charAt(0).toUpperCase() + t.slice(1).toLowerCase())),
      };

      let table = null;
      if (obj.t === PY_LIST) table = listMethods;
      else if (obj.t === PY_DICT) table = dictMethods;
      else if (obj.t === PY_STR) table = strMethods;

      if (table && table[name]) {
        const impl = table[name];
        const wrapper = (...args) => impl(obj, args);
        return tagFunction(wrapper, { __pyfunc__: true, name });
      }
      throw new PyError('AttributeError',
        `'${typeName(obj)}' object has no attribute '${name}'`, line);
    }

    subscript(obj, idx, line) {
      if (obj.t === PY_LIST || obj.t === PY_TUPLE) {
        return obj.v[this.normalizeIndex(idx, obj.v.length, line)];
      }
      if (obj.t === PY_STR) {
        const chars = [...obj.v];
        return pStr(chars[this.normalizeIndex(idx, chars.length, line)]);
      }
      if (obj.t === PY_DICT) {
        const e = dictGetEntry(obj, idx);
        if (!e) throw new PyError('KeyError', pyRepr(idx), line);
        return e[1];
      }
      throw new PyError('TypeError', `'${typeName(obj)}' object is not subscriptable`, line);
    }

    slice(obj, lower, upper, step, line) {
      const stepN = step ? num(step) : 1;
      if (stepN === 0) throw new PyError('ValueError', 'slice step cannot be zero', line);

      if (obj.t === PY_STR) {
        return pStr(this.sliceArray([...obj.v], lower, upper, stepN).join(''));
      }
      if (obj.t === PY_LIST || obj.t === PY_TUPLE) {
        const out = this.sliceArray(obj.v, lower, upper, stepN);
        return obj.t === PY_LIST ? pList(out) : pTuple(out);
      }
      throw new PyError('TypeError', `'${typeName(obj)}' object is not sliceable`, line);
    }

    sliceArray(arr, lower, upper, step) {
      const n = arr.length;
      const out = [];
      if (step > 0) {
        const rawStart = lower === null ? 0 : num(lower);
        const rawStop = upper === null ? n : num(upper);
        const start = Math.max(0, Math.min(n, rawStart < 0 ? rawStart + n : rawStart));
        const stop = Math.max(0, Math.min(n, rawStop < 0 ? rawStop + n : rawStop));
        for (let i = start; i < stop; i += step) out.push(arr[i]);
      } else {
        const rawStart = lower === null ? n - 1 : num(lower);
        const rawStop = upper === null ? -1 : num(upper);
        let start = rawStart < 0 ? rawStart + n : rawStart;
        let stop = rawStop < 0 ? rawStop + n : rawStop;
        start = Math.min(n - 1, start);
        if (upper === null) stop = -1;
        else if (rawStop < 0 && rawStop + n < 0) stop = -1;
        for (let i = start; i > stop; i += step) {
          if (i >= 0 && i < n) out.push(arr[i]);
        }
      }
      return out;
    }

    normalizeIndex(idx, length, line, allowEnd = false) {
      if (!isNumeric(idx)) {
        throw new PyError('TypeError',
          `list indices must be integers, not ${typeName(idx)}`, line);
      }
      let i = num(idx);
      const limit = length + (allowEnd ? 1 : 0);
      if (i < 0) i += length;
      if (i < 0 || i >= limit) {
        throw new PyError('IndexError', 'list index out of range', line);
      }
      return i;
    }

    iterableItems(obj, line) {
      if (obj.t === PY_LIST || obj.t === PY_TUPLE) return obj.v;
      if (obj.t === PY_STR) return [...obj.v].map(pStr);
      if (obj.t === PY_DICT) return obj.v.map(([k]) => k);
      if (obj.t === PY_RANGE) {
        const out = [];
        for (let i = 0; i < obj.len; i++) out.push(pInt(obj.start + i * obj.step));
        return out;
      }
      throw new PyError('TypeError', `'${typeName(obj)}' object is not iterable`, line);
    }

    compareOne(op, a, b, line) {
      if (op === '==') return pyEquals(a, b);
      if (op === '!=') return !pyEquals(a, b);
      if (op === 'is') {
        if (a.t === PY_NONE || b.t === PY_NONE) return a.t === PY_NONE && b.t === PY_NONE;
        if (isNumeric(a) && isNumeric(b)) return num(a) === num(b);
        return a === b;
      }
      if (op === 'in' || op === 'not in') {
        let found;
        if (b.t === PY_STR) {
          if (a.t !== PY_STR) {
            throw new PyError('TypeError',
              `'in <string>' requires string as left operand, not ${typeName(a)}`, line);
          }
          found = b.v.includes(a.v);
        } else if (b.t === PY_LIST || b.t === PY_TUPLE) {
          found = b.v.some(x => pyEquals(x, a));
        } else if (b.t === PY_DICT) {
          found = !!dictGetEntry(b, a);
        } else if (b.t === PY_RANGE) {
          found = isNumeric(a) && rangeContains(b, num(a));
        } else {
          throw new PyError('TypeError',
            `argument of type '${typeName(b)}' is not iterable`, line);
        }
        return op === 'in' ? found : !found;
      }
      const cmp = this.pyCompare(a, b, line);
      switch (op) {
        case '<': return cmp < 0;
        case '>': return cmp > 0;
        case '<=': return cmp <= 0;
        case '>=': return cmp >= 0;
        default: throw new PyError('InternalError', `未知比较运算符 ${op}`, line);
      }
    }

    pyCompare(a, b, line) {
      if (isNumeric(a) && isNumeric(b)) return numericCompare(a, b);
      if (a.t === PY_STR && b.t === PY_STR) {
        return a.v === b.v ? 0 : (a.v < b.v ? -1 : 1);
      }
      if ((a.t === PY_LIST || a.t === PY_TUPLE) && (b.t === PY_LIST || b.t === PY_TUPLE)) {
        const n = Math.min(a.v.length, b.v.length);
        for (let i = 0; i < n; i++) {
          const c = this.pyCompare(a.v[i], b.v[i], line);
          if (c !== 0) return c;
        }
        return a.v.length - b.v.length;
      }
      throw new PyError('TypeError',
        `'<' not supported between instances of '${typeName(a)}' and '${typeName(b)}'`, line);
    }

    binOp(op, a, b, line) {
      if (op === '+') {
        if (a.t === PY_STR && b.t === PY_STR) return pStr(a.v + b.v);
        if (a.t === PY_LIST && b.t === PY_LIST) return pList(a.v.concat(b.v));
        if (a.t === PY_TUPLE && b.t === PY_TUPLE) return pTuple(a.v.concat(b.v));
      }
      if (op === '*') {
        if (a.t === PY_STR && isNumeric(b)) return pStr(a.v.repeat(Math.max(0, num(b))));
        if (b.t === PY_STR && isNumeric(a)) return pStr(b.v.repeat(Math.max(0, num(a))));
        if (a.t === PY_LIST && isNumeric(b)) {
          const out = [];
          for (let i = 0; i < Math.max(0, num(b)); i++) out.push(...a.v);
          return pList(out);
        }
        if (b.t === PY_LIST && isNumeric(a)) {
          const out = [];
          for (let i = 0; i < Math.max(0, num(a)); i++) out.push(...b.v);
          return pList(out);
        }
        if ((a.t === PY_STR && !isNumeric(b)) || (b.t === PY_STR && !isNumeric(a))) {
          const seq = a.t === PY_STR ? 'str' : 'str';
          const other = a.t === PY_STR ? b : a;
          throw new PyError('TypeError',
            `can't multiply sequence by non-int of type '${typeName(other)}' (${seq})`, line);
        }
      }

      if (!isNumeric(a) || !isNumeric(b)) {
        throw new PyError('TypeError',
          `unsupported operand type(s) for ${op}: '${typeName(a)}' and '${typeName(b)}'`, line);
      }

      const isFloat = a.t === PY_FLOAT || b.t === PY_FLOAT;
      const x = num(a), y = num(b);
      const wrap = v => (isFloat ? pFloat(v) : pInt(v));

      // 只要有任何一边是大整数（BigInt），整数运算就必须全程用 BigInt，
      // 否则 2**62 这类值在 Number 里已经被舍入，后面的运算再准也没用。
      const hasBig = typeof x === 'bigint' || typeof y === 'bigint' ||
        (!isFloat && (Math.abs(x) > Number.MAX_SAFE_INTEGER ||
                      Math.abs(y) > Number.MAX_SAFE_INTEGER));

      if (!isFloat && hasBig) {
        let bx, by;
        try {
          bx = typeof x === 'bigint' ? x : BigInt(x);
          by = typeof y === 'bigint' ? y : BigInt(y);
        } catch (e) {
          // 兜底：实在转换不了就退回浮点
          return wrap(Number(x) + Number(y) * 0);
        }
        switch (op) {
          case '+': return intResult(bx + by);
          case '-': return intResult(bx - by);
          case '*': return intResult(bx * by);
          case '/':
            if (by === 0n) throw new PyError('ZeroDivisionError', 'division by zero', line);
            return pFloat(Number(bx) / Number(by));
          case '//':
            if (by === 0n) {
              throw new PyError('ZeroDivisionError', 'integer division or modulo by zero', line);
            }
            return intResult(bx / by);                 // BigInt 的 / 本身就是向下取整
          case '%': {
            if (by === 0n) {
              throw new PyError('ZeroDivisionError', 'integer division or modulo by zero', line);
            }
            let r = bx % by;
            if (r !== 0n && ((r < 0n) !== (by < 0n))) r += by;   // 符号跟随除数
            return intResult(r);
          }
          case '**':
            if (by < 0n) return pFloat(Math.pow(Number(bx), Number(by)));
            return intResult(intPow(bx, Number(by)));
          default:
            throw new PyError('InternalError', `未实现的运算符 ${op}`, line);
        }
      }

      switch (op) {
        case '+': return wrap(x + y);
        case '-': return wrap(x - y);
        case '*': return wrap(x * y);
        case '/':
          if (y === 0) throw new PyError('ZeroDivisionError', 'division by zero', line);
          return pFloat(x / y);
        case '//':
          if (y === 0) throw new PyError('ZeroDivisionError', 'integer division or modulo by zero', line);
          return wrap(Math.floor(x / y));          // Python 的 // 向下取整，与 JS 的截断不同
        case '%':
          if (y === 0) throw new PyError('ZeroDivisionError', 'integer division or modulo by zero', line);
          return wrap(((x % y) + y) % y);          // Python 的 % 符号跟随除数
        case '**': {
          // 整数幂必须用精确整数运算：JS 的 Number 超过 2^53 会丢精度
          // （例如 2**62 会被算成 ...388000）。注意要在取幂之前就分流，
          // 否则 Math.pow 已经丢掉的精度是救不回来的。
          if (!isFloat && y >= 0) return pInt(intPow(x, y));
          if (isFloat || y < 0) return pFloat(Math.pow(x, y));
          return pInt(Math.pow(x, y));
        }
        default:
          throw new PyError('InternalError', `未实现的运算符 ${op}`, line);
      }
    }

    // --- 调用 ---

    evalCall(node, env) {
      let callee;
      let selfArg = null;

      if (node.func.kind === 'Attribute') {
        const obj = this.evaluate(node.func.value, env);
        if (isInstance(obj)) {
          const cls = obj.cls;
          if (cls.properties[node.func.name]) callee = cls.properties[node.func.name];
          else if (cls.methods[node.func.name]) callee = cls.methods[node.func.name];
          else callee = this.getAttribute(obj, node.func.name, node.line);
          selfArg = obj;
        } else {
          callee = this.getAttribute(obj, node.func.name, node.line);
        }
      } else {
        callee = this.evaluate(node.func, env);
      }

      if (typeof callee !== 'function') {
        throw new PyError('TypeError', `'${typeName(callee)}' object is not callable`, node.line);
      }

      const args = node.args.map(a => this.evaluate(a, env));
      if (callee.__builtin__) return callee(...args);

      if (node.kwargs.length) {
        const kw = {};
        for (const { name, value } of node.kwargs) kw[name] = this.evaluate(value, env);
        args.push({ __pykwargs__: kw });
      }

      if (callee.isClass) return this.instantiate(callee, args, node.line);
      if (selfArg !== null) return callee(selfArg, ...args);
      return callee(...args);
    }

    instantiate(cls, args, line) {
      const inst = { t: 'object', cls, attrs: new Map() };
      const init = cls.methods['__init__'];
      if (init) init(inst, ...args);
      else if (args.length) {
        throw new PyError('TypeError',
          `${cls.name}() takes no arguments (${args.length} given)`, line);
      }
      return inst;
    }

    // --- 内建函数 / 类型 ---

    installBuiltins(env) {
      const self = this;

      /** 注册一个内建可调用对象；isType 为真时它同时能当类型用于 isinstance */
      const register = (name, impl, isType) => {
        const wrapper = (...args) => impl(...args);
        tagFunction(wrapper, { __builtin__: true, __pyfunc__: true, name });
        if (isType) {
          // t 必须显式设置：isClassObj() 判定类型对象时要求 t === PY_FUNC
          tagFunction(wrapper, {
            t: PY_FUNC,
            isClass: true,
            isBuiltinType: true,
            methods: {},
            properties: {},
            classAttrs: new Map(),
            parent: null,
          });
        }
        env.declare(name, wrapper);
      };

      register('print', (...args) => {
        self.emit(args.map(a => pyStr(a)).join(' '));
        return PNone;
      });

      register('len', (x) => {
        if (x === undefined) throw new PyError('TypeError', 'len() takes exactly one argument (0 given)');
        if (x.t === PY_STR) return pInt([...x.v].length);
        if (x.t === PY_LIST || x.t === PY_TUPLE) return pInt(x.v.length);
        if (x.t === PY_DICT) return pInt(x.v.length);
        if (x.t === PY_RANGE) return pInt(x.len);
        throw new PyError('TypeError', `object of type '${typeName(x)}' has no len()`);
      });

      register('range', (...args) => {
        const nums = args.map(a => {
          if (!isNumeric(a)) {
            throw new PyError('TypeError',
              `'${typeName(a)}' object cannot be interpreted as an integer`);
          }
          return num(a);
        });
        if (nums.length === 1) return makeRange(0, nums[0], 1);
        if (nums.length === 2) return makeRange(nums[0], nums[1], 1);
        return makeRange(nums[0], nums[1], nums[2]);
      });

      register('int', (x, base) => {
        if (x === undefined) return pInt(0);
        if (x.t === PY_INT) return x;
        if (x.t === PY_BOOL) return pInt(x.v ? 1 : 0);
        if (x.t === PY_FLOAT) return pInt(Math.trunc(x.v));
        if (x.t === PY_STR) {
          const s = x.v.trim();
          const radix = base ? num(base) : 10;
          const parsed = parseInt(s, radix);
          if (Number.isNaN(parsed) || !/^[+-]?[0-9a-zA-Z]+$/.test(s)) {
            throw new PyError('ValueError',
              `invalid literal for int() with base ${radix}: ${pyRepr(x)}`);
          }
          return pInt(parsed);
        }
        throw new PyError('TypeError', 'int() argument must be a string or a number');
      }, true);

      register('float', (x) => {
        if (x === undefined) return pFloat(0);
        if (isNumeric(x)) return pFloat(num(x));
        if (x.t === PY_STR) {
          const parsed = parseFloat(x.v);
          if (Number.isNaN(parsed)) {
            throw new PyError('ValueError', `could not convert string to float: ${pyRepr(x)}`);
          }
          return pFloat(parsed);
        }
        throw new PyError('TypeError', 'float() argument must be a string or a number');
      }, true);

      register('str', (x) => (x === undefined ? pStr('') : pStr(pyStr(x))), true);
      register('bool', (x) => pBool(x === undefined ? false : truthy(x)), true);
      register('list', (x) => (x === undefined ? pList([]) : pList(self.iterableItems(x, null).slice())), true);
      register('tuple', (x) => (x === undefined ? pTuple([]) : pTuple(self.iterableItems(x, null).slice())), true);
      register('dict', (x) => {
        if (x === undefined) return pDict([]);
        if (x.t === PY_DICT) return pDict(x.v.map(([k, v]) => [k, v]));
        const d = pDict([]);
        for (const item of self.iterableItems(x, null)) {
          const pair = self.iterableItems(item, null);
          dictSet(d, pair[0], pair[1]);
        }
        return d;
      }, true);
      register('object', () => ({ t: 'object', cls: null, attrs: new Map() }), true);

      register('repr', (x) => pStr(pyRepr(x)));
      register('abs', (x) => {
        if (!isNumeric(x)) {
          throw new PyError('TypeError', `bad operand type for abs(): '${typeName(x)}'`);
        }
        if (x.t === PY_FLOAT || isBig(x.v)) return { t: x.t === PY_FLOAT ? PY_FLOAT : PY_INT, v: x.v < 0 ? -x.v : x.v };
        return { t: PY_INT, v: Math.abs(num(x)) };
      });
      register('min', (...args) => {
        const items = args.length === 1 ? self.iterableItems(args[0], null) : args;
        if (!items.length) throw new PyError('ValueError', 'min() arg is an empty sequence');
        return items.reduce((a, b) => (self.pyCompare(b, a, null) < 0 ? b : a));
      });
      register('max', (...args) => {
        const items = args.length === 1 ? self.iterableItems(args[0], null) : args;
        if (!items.length) throw new PyError('ValueError', 'max() arg is an empty sequence');
        return items.reduce((a, b) => (self.pyCompare(b, a, null) > 0 ? b : a));
      });
      register('sum', (xs, start) => {
        const items = self.iterableItems(xs, null);
        let total = start ? num(start) : 0;
        let anyFloat = !!(start && start.t === PY_FLOAT);
        for (const it of items) {
          if (!isNumeric(it)) {
            throw new PyError('TypeError',
              `unsupported operand type(s) for +: 'int' and '${typeName(it)}'`);
          }
          if (it.t === PY_FLOAT) anyFloat = true;
          if (!anyFloat) {
            const [x, y] = (isBig(total) || isBig(it.v))
              ? [isBig(total) ? total : BigInt(total), isBig(it.v) ? it.v : BigInt(it.v)]
              : [total, it.v];
            total = typeof x === 'bigint' ? narrow(x + y) : x + y;
          } else {
            total = Number(total) + Number(it.v);
          }
        }
        return anyFloat ? pFloat(Number(total)) : pInt(total);
      });
      register('round', (x, nd) => {
        if (!isNumeric(x)) {
          throw new PyError('TypeError', `type ${typeName(x)} doesn't define __round__ method`);
        }
        if (nd === undefined) {
          // Python 用银行家舍入：round(0.5) == 0, round(1.5) == 2
          const v = num(x);
          const floor = Math.floor(v);
          const diff = v - floor;
          let r;
          if (diff > 0.5) r = floor + 1;
          else if (diff < 0.5) r = floor;
          else r = floor % 2 === 0 ? floor : floor + 1;
          return (x.t === PY_INT || x.t === PY_BOOL) ? pInt(num(x)) : pInt(r);
        }
        const digits = num(nd);
        const factor = Math.pow(10, digits);
        const scaled = num(x) * factor;
        const floor = Math.floor(scaled);
        const diff = scaled - floor;
        let r;
        if (diff > 0.5) r = floor + 1;
        else if (diff < 0.5) r = floor;
        else r = floor % 2 === 0 ? floor : floor + 1;
        return pFloat(r / factor);
      });
      register('sorted', (xs) => {
        const out = self.iterableItems(xs, null).slice();
        out.sort((a, b) => self.pyCompare(a, b, null));
        return pList(out);
      });
      register('reversed', (xs) => pList(self.iterableItems(xs, null).slice().reverse()));
      register('enumerate', (xs) => pList(self.iterableItems(xs, null).map((v, i) => pTuple([pInt(i), v]))));
      register('zip', (...seqs) => {
        const lists = seqs.map(s => self.iterableItems(s, null));
        const n = Math.min(...lists.map(l => l.length));
        const out = [];
        for (let i = 0; i < n; i++) out.push(pTuple(lists.map(l => l[i])));
        return pList(out);
      });
      register('isinstance', (obj, cls) => {
        if (!isClassObj(cls)) {
          throw new PyError('TypeError', 'isinstance() arg 2 must be a type');
        }
        if (cls.name === 'object') return PTrue;
        if (cls.isBuiltinType) {
          const map = {
            int: [PY_INT, PY_BOOL], float: [PY_FLOAT], str: [PY_STR],
            bool: [PY_BOOL], list: [PY_LIST], dict: [PY_DICT], tuple: [PY_TUPLE],
          };
          return pBool((map[cls.name] || []).includes(obj.t));
        }
        let cur = isInstance(obj) ? obj.cls : null;
        while (cur) {
          if (cur === cls) return PTrue;
          cur = cur.parent;
        }
        return PFalse;
      });
      register('type', (obj) => {
        const name = typeName(obj);
        return {
          t: PY_FUNC, isClass: true, name, methods: {}, properties: {},
          classAttrs: new Map(), parent: null, isBuiltinType: true,
        };
      });
      register('ord', (s) => {
        if (s.t !== PY_STR || [...s.v].length !== 1) {
          throw new PyError('TypeError', 'ord() expected a character');
        }
        return pInt(s.v.codePointAt(0));
      });
      register('chr', (n) => pStr(String.fromCodePoint(num(n))));
      register('any', (xs) => pBool(self.iterableItems(xs, null).some(truthy)));
      register('all', (xs) => pBool(self.iterableItems(xs, null).every(truthy)));
      register('divmod', (a, b) => {
        if (num(b) === 0) throw new PyError('ZeroDivisionError', 'integer division or modulo by zero');
        if (a.t === PY_INT && b.t === PY_INT && (isBig(a.v) || isBig(b.v))) {
          const [x, y] = promoteInts(a, b);
          let r = x % y;
          if (r !== 0n && ((r < 0n) !== (y < 0n))) r += y;
          return pTuple([intResult(x / y), intResult(r)]);
        }
        return pTuple([
          pInt(Math.floor(num(a) / num(b))),
          pInt(((num(a) % num(b)) + num(b)) % num(b)),
        ]);
      });
      register('hasattr', (obj, name) => {
        if (name.t !== PY_STR) throw new PyError('TypeError', 'hasattr(): attribute name must be string');
        return pBool(self.hasAttribute(obj, name.v));
      });
    }

    // --- 模块 ---

    installModules(env) {
      const self = this;

      const reg = (name, members) => {
        this.modules[name] = { t: PY_MODULE, name, members };
      };

      // random：xorshift32，同一种子结果可复现，便于判题
      let seedState = 123456789;
      const nextRandom = () => {
        seedState ^= seedState << 13; seedState >>>= 0;
        seedState ^= seedState >>> 17;
        seedState ^= seedState << 5; seedState >>>= 0;
        return seedState / 4294967296;
      };
      const rfn = (name, impl) => {
        const w = (...args) => impl(...args);
        return tagFunction(w, { __builtin__: true, __pyfunc__: true, name });
      };

      reg('random', {
        random: rfn('random', () => pFloat(nextRandom())),
        seed: rfn('seed', (s) => { seedState = (num(s) >>> 0) || 1; return PNone; }),
        randint: rfn('randint', (a, b) => {
          const lo = num(a), hi = num(b);
          return pInt(lo + Math.floor(nextRandom() * (hi - lo + 1)));
        }),
        uniform: rfn('uniform', (a, b) => pFloat(num(a) + nextRandom() * (num(b) - num(a)))),
        choice: rfn('choice', (seq) => {
          const items = self.iterableItems(seq, null);
          if (!items.length) throw new PyError('IndexError', 'Cannot choose from an empty sequence');
          return items[Math.floor(nextRandom() * items.length)];
        }),
        shuffle: rfn('shuffle', (seq) => {
          const items = self.iterableItems(seq, null);
          for (let i = items.length - 1; i > 0; i--) {
            const j = Math.floor(nextRandom() * (i + 1));
            const tmp = items[i]; items[i] = items[j]; items[j] = tmp;
          }
          return PNone;
        }),
      });

      reg('math', {
        pi: pFloat(Math.PI),
        e: pFloat(Math.E),
        sqrt: rfn('sqrt', x => pFloat(Math.sqrt(num(x)))),
        floor: rfn('floor', x => pInt(Math.floor(num(x)))),
        ceil: rfn('ceil', x => pInt(Math.ceil(num(x)))),
        fabs: rfn('fabs', x => pFloat(Math.abs(num(x)))),
        sin: rfn('sin', x => pFloat(Math.sin(num(x)))),
        cos: rfn('cos', x => pFloat(Math.cos(num(x)))),
        pow: rfn('pow', (a, b) => pFloat(Math.pow(num(a), num(b)))),
        hypot: rfn('hypot', (a, b) => pFloat(Math.hypot(num(a), num(b)))),
      });

      reg('time', {
        time: rfn('time', () => pFloat(Date.now() / 1000)),
        sleep: rfn('sleep', () => PNone),
      });

      // enum：只实现成员取值与打印，够教学用
      const enumFactory = (typeNameStr, members) => {
        const cls = {
          t: PY_FUNC, isClass: true, name: typeNameStr,
          methods: {}, properties: {}, classAttrs: new Map(), parent: null,
          isEnum: true,
        };
        for (const [memberName, memberValue] of Object.entries(members)) {
          const member = { t: 'object', cls: null, attrs: new Map(), isEnumMember: true };
          member.enumType = typeNameStr;
          member.memberName = memberName;
          member.attrs.set('name', pStr(memberName));
          member.attrs.set('value', memberValue);
          const reprFn = () => pStr(`${typeNameStr}.${memberName}`);
          tagFunction(reprFn, { __pyfunc__: true, name: '__repr__' });
          cls.methods['__repr__'] = reprFn;
          const strFn = () => pStr(`${typeNameStr}.${memberName}`);
          tagFunction(strFn, { __pyfunc__: true, name: '__str__' });
          cls.methods['__str__'] = strFn;
          cls.classAttrs.set(memberName, member);
        }
        return cls;
      };

      const EnumWrapper = function (nameArg, spec) {
        const members = {};
        if (spec && spec.t === PY_STR) {
          let idx = 1;
          for (const token of spec.v.split(/[\s,]+/).filter(Boolean)) members[token] = pInt(idx++);
        } else if (spec && (spec.t === PY_LIST || spec.t === PY_TUPLE)) {
          for (const pair of spec.v) {
            const parts = self.iterableItems(pair, null);
            members[parts[0].v] = parts[1];
          }
        }
        return enumFactory(nameArg.v, members);
      };
      tagFunction(EnumWrapper, {
        __builtin__: true, __pyfunc__: true, name: 'Enum',
        t: PY_FUNC, isClass: true, isEnumFactory: true,
        methods: {}, properties: {}, classAttrs: new Map(), parent: null,
      });
      reg('enum', { Enum: EnumWrapper });

      for (const mod of Object.values(this.modules)) env.declare(mod.name, mod);
    }

    getModule(name, line) {
      const mod = this.modules[name];
      if (!mod) throw new PyError('ModuleNotFoundError', `No module named '${name}'`, line);
      return mod;
    }
  }

  // ==========================================================================
  // 导出
  // ==========================================================================

  PetPy.PyError = PyError;
  PetPy.lex = lex;
  PetPy.parse = (src) => new Parser(lex(src)).parseProgram();
  PetPy.pyRepr = pyRepr;
  PetPy.version = '1.1.0';
  global.PetPy = PetPy;

  if (typeof module !== 'undefined' && module.exports) module.exports = PetPy;

})(typeof window !== 'undefined' ? window : globalThis);
