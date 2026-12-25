using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;

// One application-specific, local Windows user entry. Never enumerate other credentials.
internal sealed class LoginVault
{
    internal const string Target = "HAIOS.CLI/v2/remembered-login";
    private readonly string target;
    internal LoginVault(string targetName) { target = targetName; }
    private const uint Generic = 1, LocalMachine = 2;
    private const int NotFound = 1168;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct Credential
    {
        public uint Flags, Type;
        public string TargetName, Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public uint Size;
        public IntPtr Blob;
        public uint Persist, AttributeCount;
        public IntPtr Attributes, TargetAlias;
        public string UserName;
    }
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true, ExactSpelling=true)]
    private static extern bool CredWriteW(ref Credential credential, uint flags);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true, ExactSpelling=true)]
    private static extern bool CredReadW(string name, uint type, uint flags, out IntPtr result);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true, ExactSpelling=true)]
    private static extern bool CredDeleteW(string name, uint type, uint flags);
    [DllImport("advapi32.dll", ExactSpelling=true)]
    private static extern void CredFree(IntPtr pointer);

    private static void Fail(int code)
    {
        throw new IOException("Windows Credential Manager error " + code + ": " + new Win32Exception(code).Message);
    }
    internal void Put(string site, string user, string password)
    {
        if (String.IsNullOrEmpty(password) || password.Length > 1280 || password.IndexOf('\0') >= 0 ||
            user.IndexOf('\0') >= 0 || site.IndexOf('\0') >= 0)
            throw new ArgumentException("Login cannot be stored in Windows Credential Manager.");
        var c = new Credential { Type=Generic, Persist=LocalMachine, TargetName=target, Comment=site,
            UserName=user, Size=(uint)password.Length*2, Blob=Marshal.StringToCoTaskMemUni(password) };
        try { if (!CredWriteW(ref c,0)) Fail(Marshal.GetLastWin32Error()); }
        finally { Marshal.ZeroFreeCoTaskMemUnicode(c.Blob); }
    }
    internal string Get(string site, string user)
    {
        IntPtr ptr;
        if (!CredReadW(target,Generic,0,out ptr))
        {
            int code=Marshal.GetLastWin32Error();
            if (code==NotFound) return null;
            Fail(code);
        }
        try
        {
            var c = (Credential)Marshal.PtrToStructure(ptr,typeof(Credential));
            if (c.Type!=Generic || c.Comment!=site || c.UserName!=user || c.Size==0 ||
                c.Size>2560 || c.Size%2!=0 || c.Blob==IntPtr.Zero) return null;
            try { return Marshal.PtrToStringUni(c.Blob,(int)c.Size/2); }
            finally { for (int i=0;i<c.Size;i++) Marshal.WriteByte(c.Blob,i,0); }
        }
        finally { CredFree(ptr); }
    }
    internal void Forget()
    {
        if (!CredDeleteW(target,Generic,0))
        {
            int code=Marshal.GetLastWin32Error();
            if (code!=NotFound) Fail(code);
        }
    }
}
