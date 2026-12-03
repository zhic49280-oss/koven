; P5-04 安装期收尾，两条线都不允许让安装器失败：
;
;   1) 把 <安装目录>\bin 加进 HKCU\Environment\Path（用户 PATH，非系统 PATH），
;      卸载时精确移除该段；全程广播 WM_SETTINGCHANGE，让新开的终端立即生效。
;   2) CLI 是主产物：机器上还没有 koven 时，用随包 wheel 在用户目录建独立 venv
;      （%LOCALAPPDATA%\Koven\cli）静默安装；找不到 Python 或安装失败只写一份
;      提示文件（CLI-INSTALL.txt），**绝不 Abort**——桌面端必须能装上。
;
; 由 electron-builder 的 nsis.include 引入；customInstall 在文件拷贝完成后执行，
; customUnInstall 在卸载文件前执行（此时 $INSTDIR 仍有效）。

!include "LogicLib.nsh"
!include "WinMessages.nsh"
!include "StrFunc.nsh"

!ifdef BUILD_UNINSTALLER
  ${UnStrStr}
  ${UnStrRep}
!else
  ${StrStr}
  ${StrRep}
!endif

!define DEVSWARM_BIN "$INSTDIR\bin"
!define DEVSWARM_ENV_KEY "Environment"

; ---- CLI wheel / venv 位置 -------------------------------------------------
; wheel 由 scripts/build_installer.py 产出 → electron-builder extraResources
; ``to: cli``，最终落在 <安装目录>\resources\cli\<wheel>。
; 文件名保持 PEP 427 原样（dev_swarm_backend-<version>-py3-none-any.whl）：
; 改名成 koven-<version>-py3-none-any.whl 后 pip/uv 会校验 dist-info 前缀与
; 文件名是否一致，不一致直接拒装（实测 uv: "The .dist-info directory ... does
; not start with the normalized package name"）。所以这里按 *.whl 通配找。
!define DEVSWARM_WHEEL_DIR_DEFAULT "$INSTDIR\resources\cli"
!ifndef DEVSWARM_WHEEL_DIR
  !define DEVSWARM_WHEEL_DIR "${DEVSWARM_WHEEL_DIR_DEFAULT}"
!endif
!ifndef DEVSWARM_CLI_HOME
  !define DEVSWARM_CLI_HOME "$LOCALAPPDATA\Koven\cli"
!endif
!ifndef DEVSWARM_DATA_DIR
  !define DEVSWARM_DATA_DIR "$LOCALAPPDATA\Koven"
!endif
!ifndef DEVSWARM_CLI_HINT
  !define DEVSWARM_CLI_HINT "${DEVSWARM_DATA_DIR}\CLI-INSTALL.txt"
!endif

; 提示：上面这些 define 允许 `makensis -D...` 覆盖，仅供
; scripts/check_cli_bundle.py 在 .tmp 里做运行时探针（不碰用户目录）。

!macro DEVSWARM_BROADCAST_ENV
  SendMessage ${HWND_BROADCAST} ${WM_SETTINGCHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend

!ifndef BUILD_UNINSTALLER
; 把栈顶目录追加进 HKCU\Environment\Path（已存在则不动）。
; 用法：Push "D:\some\dir"; Call DevSwarmAppendUserPath
; 覆盖 $0-$3 与 $R9（调用方不要依赖这些寄存器）。
Function DevSwarmAppendUserPath
  Pop $R9
  ReadRegStr $0 HKCU "${DEVSWARM_ENV_KEY}" "Path"
  StrCpy $3 ";$0;"
  ${StrStr} $1 "$3" ";$R9;"
  ${If} $1 != ""
    Return
  ${EndIf}
  ; 去掉末尾分号，避免追加后出现 ';;'
  ${Do}
    StrCpy $2 "$0" 1 -1
    ${If} $2 == ";"
      StrCpy $0 "$0" -1
    ${Else}
      ${ExitDo}
    ${EndIf}
  ${Loop}
  ${If} $0 == ""
    StrCpy $0 "$R9"
  ${Else}
    StrCpy $0 "$0;$R9"
  ${EndIf}
  WriteRegExpandStr HKCU "${DEVSWARM_ENV_KEY}" "Path" "$0"
  !insertmacro DEVSWARM_BROADCAST_ENV
FunctionEnd
!endif

!ifndef BUILD_UNINSTALLER
; 写一份人类可读的「手动装 CLI」提示。静默：任何一步出错直接返回。
; 覆盖 $9。
Function DevSwarmWriteCliHint
  CreateDirectory "${DEVSWARM_DATA_DIR}"
  ClearErrors
  FileOpen $9 "${DEVSWARM_CLI_HINT}" w
  ${If} ${Errors}
    Return
  ${EndIf}
  FileWrite $9 "Koven CLI 没有自动安装（没找到 Python 3.11–3.13，或安装失败了）。$\r$\n"
  FileWrite $9 "$\r$\n"
  FileWrite $9 "手动安装（需要 Python 3.11–3.13；联网时 pip 会一起装依赖）：$\r$\n"
  FileWrite $9 "  py -3.11 -m venv $\"${DEVSWARM_CLI_HOME}$\"$\r$\n"
  FileWrite $9 "  $\"${DEVSWARM_CLI_HOME}\Scripts\python.exe$\" -m pip install $\"${DEVSWARM_WHEEL_DIR}\*.whl$\"$\r$\n"
  FileWrite $9 "$\r$\n"
  FileWrite $9 "装好后重开终端，运行 koven。$\r$\n"
  FileClose $9
FunctionEnd
!endif

; 静默安装 CLI（幂等）。顺序：
;   a. venv 里已有 koven.exe → 只确保 Scripts 在 PATH 上；
;   b. PATH 上已有 koven.exe / koven.cmd（pipx / uv tool / 手工装）→ 不动，
;      绝不覆盖用户环境；
;   c. 找 Python：随包 resources\python\python.exe（PyInstaller onedir 目前不带
;      python.exe，留位置给以后）→ $WINDIR\py.exe 的 3.13/3.12/3.11（都要真跑
;      版本检查，必须落在 >=3.11,<3.14）；都没有 → 写提示文件后跳过；
;   d. <python> -m venv --clear %LOCALAPPDATA%\Koven\cli，再 pip install 随包
;      wheel（带依赖，CLI 运行期需要 fastapi/pydantic 等），成功才把
;      venv\Scripts 加进 PATH；任何一步失败只写提示文件。
; 覆盖 $R0-$R8。
!macro DEVSWARM_ENSURE_CLI
  ${If} ${FileExists} "${DEVSWARM_CLI_HOME}\Scripts\koven.exe"
    DetailPrint "[koven] CLI 已存在：${DEVSWARM_CLI_HOME}"
    Push "${DEVSWARM_CLI_HOME}\Scripts"
    Call DevSwarmAppendUserPath
  ${Else}
    ; ---- b) PATH 上已有 koven？------------------------------------------
    ; 注意：``where koven`` **不会**匹配 koven.exe / koven.cmd（实测 Windows
    ; where.exe 要求带扩展名），必须分别查 koven.exe（pipx / uv tool / pip
    ; 装的 console script）和 koven.cmd（本安装器写的 shim）。
    nsExec::ExecToStack '"$SYSDIR\where.exe" koven.exe'
    Pop $R0
    Pop $R1
    ${If} $R0 != "0"
      nsExec::ExecToStack '"$SYSDIR\where.exe" koven.cmd'
      Pop $R0
      Pop $R1
    ${EndIf}
    ${If} $R0 == "0"
      DetailPrint "[koven] PATH 上已有 koven，跳过 CLI 安装"
    ${Else}
      ; ---- c) 找可用的 Python（backend requires-python >=3.11,<3.14） ----
      ; 不能只靠 ``py -3``：默认解释器可能是 3.10（实测本机就是），装依赖会以
      ; "uvicorn requires >=3.11" 失败，白建一个坏 venv。所以按 3.13/3.12/3.11
      ; 逐个真跑版本检查，退出码 0 才用。
      StrCpy $R2 ""
      StrCpy $R5 ""
      ${If} ${FileExists} "$INSTDIR\resources\python\python.exe"
        StrCpy $R2 "$INSTDIR\resources\python\python.exe"
        nsExec::ExecToStack /TIMEOUT=30000 '"$R2" -c "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)"'
        Pop $R7
        Pop $R8
        ${If} $R7 != "0"
          StrCpy $R2 ""
        ${EndIf}
      ${ElseIf} ${FileExists} "$WINDIR\py.exe"
        StrCpy $R2 "$WINDIR\py.exe"
        nsExec::ExecToStack /TIMEOUT=30000 '"$R2" -3.13 -c "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)"'
        Pop $R7
        Pop $R8
        ${If} $R7 == "0"
          StrCpy $R5 "-3.13"
        ${Else}
          nsExec::ExecToStack /TIMEOUT=30000 '"$R2" -3.12 -c "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)"'
          Pop $R7
          Pop $R8
          ${If} $R7 == "0"
            StrCpy $R5 "-3.12"
          ${Else}
            nsExec::ExecToStack /TIMEOUT=30000 '"$R2" -3.11 -c "import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)"'
            Pop $R7
            Pop $R8
            ${If} $R7 == "0"
              StrCpy $R5 "-3.11"
            ${EndIf}
          ${EndIf}
        ${EndIf}
        ${If} $R5 == ""
          StrCpy $R2 ""    ; py launcher 上没有任何 3.11~3.13
        ${EndIf}
      ${EndIf}

      ${If} $R2 == ""
        DetailPrint "[koven] 未找到可用的 Python，跳过 CLI 自动安装（已写提示文件）"
        Call DevSwarmWriteCliHint
      ${Else}
        ; ---- d) venv + wheel ------------------------------------------
        DetailPrint "[koven] 创建 CLI venv：${DEVSWARM_CLI_HOME}（$R2 $R5）"
        ClearErrors
        nsExec::ExecToStack /TIMEOUT=180000 '"$R2" $R5 -m venv --clear "${DEVSWARM_CLI_HOME}"'
        Pop $R3
        Pop $R4
        ${If} $R3 != "0"
          DetailPrint "[koven] venv 创建失败（exit $R3），跳过 CLI 安装"
          Call DevSwarmWriteCliHint
        ${Else}
          FindFirst $R5 $R6 "${DEVSWARM_WHEEL_DIR}\*.whl"
          ${If} $R6 == ""
            FindClose $R5
            DetailPrint "[koven] 安装包里没有 CLI wheel，跳过"
            Call DevSwarmWriteCliHint
          ${Else}
            DetailPrint "[koven] 安装 CLI wheel：$R6（首次需联网拉依赖，可能要几分钟）"
            nsExec::ExecToStack /TIMEOUT=900000 '"${DEVSWARM_CLI_HOME}\Scripts\python.exe" -m pip install --disable-pip-version-check --no-cache-dir "${DEVSWARM_WHEEL_DIR}\$R6"'
            Pop $R7
            Pop $R8
            FindClose $R5
            ${If} $R7 != "0"
              DetailPrint "[koven] CLI wheel 安装失败（exit $R7），保留提示文件"
              Call DevSwarmWriteCliHint
            ${Else}
              DetailPrint "[koven] CLI 安装完成：${DEVSWARM_CLI_HOME}\Scripts\koven.exe"
              Push "${DEVSWARM_CLI_HOME}\Scripts"
              Call DevSwarmAppendUserPath
            ${EndIf}
          ${EndIf}
        ${EndIf}
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro customInstall
  Push "${DEVSWARM_BIN}"
  Call DevSwarmAppendUserPath
  !insertmacro DEVSWARM_ENSURE_CLI
!macroend

!macro customUnInstall
  ReadRegStr $0 HKCU "${DEVSWARM_ENV_KEY}" "Path"
  StrCpy $4 "$0"
  StrCpy $5 "$0"
  ; 精确按「路径段」删除：先处理中间段，再处理首/尾/唯一段。
  ${UnStrRep} $5 "$5" ";${DEVSWARM_BIN};" ";"
  ${UnStrRep} $5 "$5" ";${DEVSWARM_BIN}" ""
  ${UnStrRep} $5 "$5" "${DEVSWARM_BIN};" ""
  ${UnStrRep} $5 "$5" "${DEVSWARM_BIN}" ""
  ; 折叠可能的 ';;'
  ${Do}
    ${UnStrStr} $1 "$5" ";;"
    ${If} $1 == ""
      ${ExitDo}
    ${EndIf}
    ${UnStrRep} $5 "$5" ";;" ";"
  ${Loop}
  ; 去掉首尾分号
  ${Do}
    StrCpy $2 "$5" 1
    ${If} $2 == ";"
      StrCpy $5 "$5" "" 1
    ${Else}
      ${ExitDo}
    ${EndIf}
  ${Loop}
  ${Do}
    StrCpy $2 "$5" 1 -1
    ${If} $2 == ";"
      StrCpy $5 "$5" -1
    ${Else}
      ${ExitDo}
    ${EndIf}
  ${Loop}

  ${If} "$5" != "$4"
    ${If} "$5" == ""
      ; 用户 PATH 只有我们这一段：删值而不是留下空串。
      DeleteRegValue HKCU "${DEVSWARM_ENV_KEY}" "Path"
    ${Else}
      WriteRegExpandStr HKCU "${DEVSWARM_ENV_KEY}" "Path" "$5"
    ${EndIf}
    !insertmacro DEVSWARM_BROADCAST_ENV
  ${EndIf}
  ; 注意：$LOCALAPPDATA\Koven\cli（用户级 CLI venv）**故意不删**。
  ; CLI 是主产物，卸载桌面壳不该把用户的 koven 命令一起带走；用户要清可自行
  ; 删除该目录并从 PATH 里去掉 Scripts。
!macroend
