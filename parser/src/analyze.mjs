// @ts-check
/**
 * Fact extraction for TypeScript / JavaScript sources.
 *
 * Only `ts.createSourceFile` is used: a purely syntactic parse of an in-memory string.
 * No Program, no type checker, no module resolution, no file-system access. The input is
 * untrusted repository content; nothing in it is ever evaluated.
 */
import ts from 'typescript';

export const PARSER_VERSION = `cp-parser/1.0.0 typescript/${ts.version}`;

/** Hard cap on AST nodes visited per file; protects the worker from pathological inputs. */
const MAX_NODES_PER_FILE = 250_000;
const MAX_SNIPPET = 240;

/** @param {string} path */
export function scriptKindFor(path) {
  const lower = path.toLowerCase();
  if (lower.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (lower.endsWith('.ts') || lower.endsWith('.mts') || lower.endsWith('.cts')) return ts.ScriptKind.TS;
  if (lower.endsWith('.jsx')) return ts.ScriptKind.JSX;
  if (lower.endsWith('.js') || lower.endsWith('.mjs') || lower.endsWith('.cjs')) return ts.ScriptKind.JS;
  return null;
}

class NodeBudgetExceeded extends Error {}

/**
 * @param {ts.SourceFile} sf
 * @param {number} pos
 */
function lineOf(sf, pos) {
  return sf.getLineAndCharacterOfPosition(pos).line + 1;
}

/** @param {ts.Node} node */
function isFunctionLike(node) {
  return (
    ts.isFunctionDeclaration(node) ||
    ts.isFunctionExpression(node) ||
    ts.isArrowFunction(node) ||
    ts.isMethodDeclaration(node) ||
    ts.isConstructorDeclaration(node) ||
    ts.isGetAccessorDeclaration(node) ||
    ts.isSetAccessorDeclaration(node)
  );
}

/**
 * Best-effort readable name for a function-like node.
 * @param {ts.Node} node
 * @param {ts.SourceFile} sf
 */
function functionName(node, sf) {
  /** @type {string | undefined} */
  let own;
  if ((ts.isFunctionDeclaration(node) || ts.isFunctionExpression(node)) && node.name) own = node.name.text;
  if (ts.isMethodDeclaration(node) || ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node)) {
    own = node.name.getText(sf);
  }
  if (ts.isConstructorDeclaration(node)) own = 'constructor';
  if (!own) {
    const parent = node.parent;
    if (parent && ts.isVariableDeclaration(parent) && ts.isIdentifier(parent.name)) own = parent.name.text;
    else if (parent && ts.isPropertyAssignment(parent)) own = parent.name.getText(sf);
    else if (parent && ts.isPropertyDeclaration(parent)) own = parent.name.getText(sf);
    else if (parent && ts.isExportAssignment(parent)) own = 'default';
  }
  // Qualify class members with the class name.
  const cls = node.parent && ts.isClassLike(node.parent) ? node.parent : undefined;
  const clsName = cls && cls.name ? cls.name.text : undefined;
  const base = own ?? `<anonymous@${lineOf(sf, node.getStart(sf))}>`;
  return clsName ? `${clsName}.${base}` : base;
}

/** @param {ts.Node} node */
function isDecisionPoint(node) {
  switch (node.kind) {
    case ts.SyntaxKind.IfStatement:
    case ts.SyntaxKind.ConditionalExpression:
    case ts.SyntaxKind.CaseClause:
    case ts.SyntaxKind.ForStatement:
    case ts.SyntaxKind.ForInStatement:
    case ts.SyntaxKind.ForOfStatement:
    case ts.SyntaxKind.WhileStatement:
    case ts.SyntaxKind.DoStatement:
    case ts.SyntaxKind.CatchClause:
      return true;
    case ts.SyntaxKind.BinaryExpression: {
      const op = /** @type {ts.BinaryExpression} */ (node).operatorToken.kind;
      return (
        op === ts.SyntaxKind.AmpersandAmpersandToken ||
        op === ts.SyntaxKind.BarBarToken ||
        op === ts.SyntaxKind.QuestionQuestionToken ||
        op === ts.SyntaxKind.AmpersandAmpersandEqualsToken ||
        op === ts.SyntaxKind.BarBarEqualsToken ||
        op === ts.SyntaxKind.QuestionQuestionEqualsToken
      );
    }
    default:
      return false;
  }
}

/** @param {ts.Expression} expr */
function stringLiteralValue(expr) {
  if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)) return expr.text;
  return null;
}

/** @param {ts.Expression} callee */
function calleeName(callee) {
  if (ts.isIdentifier(callee)) return { base: null, name: callee.text };
  if (ts.isPropertyAccessExpression(callee) && ts.isIdentifier(callee.name)) {
    const base = ts.isIdentifier(callee.expression) ? callee.expression.text : null;
    return { base, name: callee.name.text };
  }
  return null;
}

const GLOBAL_BASES = new Set([null, 'window', 'globalThis', 'self', 'global']);

/**
 * Analyse one file.
 * @param {string} path
 * @param {string} content
 */
export function analyzeFile(path, content) {
  const kind = scriptKindFor(path);
  if (kind === null) {
    return { path, ok: false, unsupported: true, error: 'unsupported file type for parsing' };
  }
  const sf = ts.createSourceFile(path, content, ts.ScriptTarget.Latest, true, kind);

  /** @type {{line:number, column:number, message:string}[]} */
  const diagnostics = [];
  // `parseDiagnostics` is the syntactic diagnostic list produced by createSourceFile.
  // It is not in the public typings, so access it defensively.
  const parseDiagnostics = /** @type {any} */ (sf).parseDiagnostics ?? [];
  for (const d of parseDiagnostics.slice(0, 50)) {
    const pos = sf.getLineAndCharacterOfPosition(d.start ?? 0);
    diagnostics.push({
      line: pos.line + 1,
      column: pos.character + 1,
      message: ts.flattenDiagnosticMessageText(d.messageText, ' ').slice(0, 300),
    });
  }

  /** @type {any[]} */ const imports = [];
  /** @type {any[]} */ const unsupportedImports = [];
  /** @type {any[]} */ const dynamicCode = [];
  /** @type {any[]} */ const functions = [];

  let visited = 0;
  const tick = () => {
    visited += 1;
    if (visited > MAX_NODES_PER_FILE) throw new NodeBudgetExceeded();
  };

  /**
   * @param {ts.Node} node
   * @param {string} kindLabel
   */
  const pushDynamic = (node, kindLabel) => {
    const start = node.getStart(sf);
    dynamicCode.push({
      kind: kindLabel,
      line: lineOf(sf, start),
      endLine: lineOf(sf, node.getEnd()),
      text: node.getText(sf).replace(/\s+/g, ' ').slice(0, MAX_SNIPPET),
    });
  };

  /** @param {ts.Node} node */
  const visit = (node) => {
    tick();
    if (ts.isImportDeclaration(node)) {
      const spec = stringLiteralValue(/** @type {ts.Expression} */ (node.moduleSpecifier));
      if (spec !== null) {
        const typeOnly = !!node.importClause?.isTypeOnly;
        imports.push({ specifier: spec, kind: typeOnly ? 'type' : 'static', line: lineOf(sf, node.getStart(sf)) });
      }
    } else if (ts.isExportDeclaration(node) && node.moduleSpecifier) {
      const spec = stringLiteralValue(/** @type {ts.Expression} */ (node.moduleSpecifier));
      if (spec !== null) {
        imports.push({ specifier: spec, kind: node.isTypeOnly ? 'type' : 'reexport', line: lineOf(sf, node.getStart(sf)) });
      }
    } else if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
      const spec = stringLiteralValue(node.moduleReference.expression);
      if (spec !== null) imports.push({ specifier: spec, kind: 'require', line: lineOf(sf, node.getStart(sf)) });
    } else if (ts.isCallExpression(node)) {
      const line = lineOf(sf, node.getStart(sf));
      if (node.expression.kind === ts.SyntaxKind.ImportKeyword) {
        const arg = node.arguments[0];
        const spec = arg ? stringLiteralValue(arg) : null;
        if (spec !== null) imports.push({ specifier: spec, kind: 'dynamic', line });
        else unsupportedImports.push({ line, reason: 'dynamic import() with a non-literal specifier', text: node.getText(sf).slice(0, MAX_SNIPPET) });
      } else {
        const callee = calleeName(node.expression);
        if (callee && callee.base === null && callee.name === 'require' && node.arguments.length === 1) {
          const spec = stringLiteralValue(node.arguments[0]);
          if (spec !== null) imports.push({ specifier: spec, kind: 'require', line });
          else unsupportedImports.push({ line, reason: 'require() with a non-literal specifier', text: node.getText(sf).slice(0, MAX_SNIPPET) });
        }
        if (callee && GLOBAL_BASES.has(callee.base)) {
          if (callee.name === 'eval') pushDynamic(node, 'eval');
          else if (callee.name === 'Function' && callee.base === null) pushDynamic(node, 'function-constructor');
          else if ((callee.name === 'setTimeout' || callee.name === 'setInterval') && node.arguments[0] && stringLiteralValue(node.arguments[0]) !== null) {
            pushDynamic(node, 'string-timer');
          }
        }
      }
    } else if (ts.isNewExpression(node)) {
      const callee = calleeName(node.expression);
      if (callee && GLOBAL_BASES.has(callee.base) && callee.name === 'Function') pushDynamic(node, 'function-constructor');
    }

    if (isFunctionLike(node)) {
      let decisions = 0;
      /** @param {ts.Node} inner */
      const count = (inner) => {
        tick();
        if (inner !== node && isFunctionLike(inner)) return; // nested functions are measured separately
        if (isDecisionPoint(inner)) decisions += 1;
        ts.forEachChild(inner, count);
      };
      ts.forEachChild(node, count);
      functions.push({
        name: functionName(node, sf),
        line: lineOf(sf, node.getStart(sf)),
        endLine: lineOf(sf, node.getEnd()),
        complexity: 1 + decisions,
      });
    }
    ts.forEachChild(node, visit);
  };

  try {
    visit(sf);
  } catch (err) {
    if (err instanceof NodeBudgetExceeded) {
      return { path, ok: false, error: `AST node budget exceeded (${MAX_NODES_PER_FILE})`, diagnostics };
    }
    throw err;
  }

  return {
    path,
    ok: true,
    diagnostics,
    imports,
    unsupportedImports,
    dynamicCode,
    functions,
    comments: collectComments(sf),
    nodeCount: visited,
  };
}

/**
 * Collect real comments by walking the token stream produced by the parser, so that
 * comment-like text inside strings, template literals, regexes or JSX text is never
 * reported as a comment.
 * @param {ts.SourceFile} sf
 */
function collectComments(sf) {
  const text = sf.getFullText();
  /** @type {Map<number, {line:number, endLine:number, text:string}>} */
  const seen = new Map();
  /** JSX text spans: comment-like text inside them is content, not a comment. */
  /** @type {[number, number][]} */
  const jsxText = [];
  /** @param {ts.Node} node */
  const findJsx = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) jsxText.push([node.getFullStart(), node.getEnd()]);
    ts.forEachChild(node, findJsx);
  };
  findJsx(sf);
  const inJsxText = (/** @type {number} */ pos) => jsxText.some(([s, e]) => pos >= s && pos < e);
  /** @param {ts.CommentRange[] | undefined} ranges */
  const add = (ranges) => {
    for (const r of ranges ?? []) {
      if (seen.has(r.pos) || inJsxText(r.pos)) continue;
      seen.set(r.pos, {
        line: lineOf(sf, r.pos),
        endLine: lineOf(sf, r.end),
        text: text.slice(r.pos, r.end).slice(0, 1000),
      });
    }
  };
  /** @param {ts.Node} node */
  const walk = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) return; // JSX text is content, not trivia
    add(ts.getLeadingCommentRanges(text, node.getFullStart()));
    add(ts.getTrailingCommentRanges(text, node.getEnd()));
    for (const child of node.getChildren(sf)) walk(child);
  };
  walk(sf);
  return [...seen.values()].sort((a, b) => a.line - b.line);
}

/**
 * Parse tsconfig/jsconfig text (JSON with comments) and return only the path-mapping
 * options the import resolver needs. `extends` is reported, never followed.
 * @param {string} path
 * @param {string} content
 */
export function parseTsconfig(path, content) {
  const result = ts.parseConfigFileTextToJson(path, content);
  if (result.error) {
    return { path, ok: false, error: ts.flattenDiagnosticMessageText(result.error.messageText, ' ') };
  }
  const opts = result.config?.compilerOptions ?? {};
  /** @type {Record<string,string[]>} */
  const paths = {};
  if (opts.paths && typeof opts.paths === 'object') {
    for (const [k, v] of Object.entries(opts.paths)) {
      if (Array.isArray(v)) paths[k] = v.filter((x) => typeof x === 'string');
    }
  }
  return {
    path,
    ok: true,
    baseUrl: typeof opts.baseUrl === 'string' ? opts.baseUrl : null,
    paths,
    extends: typeof result.config?.extends === 'string' ? result.config.extends : null,
  };
}
