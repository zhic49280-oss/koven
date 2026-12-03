; P5-04：把 <安装目录>\bin 加进 HKCU\Environment\Path（用户 PATH，非系统 PATH），
; 卸载时精确移除该段；全程广播 WM_SETTINGCHANGE，让新开的终端立即生效。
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

!macro DEVSWARM_BROADCAST_ENV
  SendMessage ${HWND_BROADCAST} ${WM_SETTINGCHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend

!macro customInstall
  ReadRegStr $0 HKCU "${DEVSWARM_ENV_KEY}" "Path"
  StrCpy $3 ";$0;"
  ${StrStr} $1 "$3" ";${DEVSWARM_BIN};"
  ${If} $1 == ""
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
      StrCpy $0 "${DEVSWARM_BIN}"
    ${Else}
      StrCpy $0 "$0;${DEVSWARM_BIN}"
    ${EndIf}
    WriteRegExpandStr HKCU "${DEVSWARM_ENV_KEY}" "Path" "$0"
    !insertmacro DEVSWARM_BROADCAST_ENV
  ${EndIf}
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
!macroend
