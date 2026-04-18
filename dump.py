#!/usr/bin/env python3
import argparse,sys,glob

##########################################################################
##########################################################################

def dump(f,options):
    offset=0

    cols=range(options.cols)

    while 1:
        row=f.read(options.cols)

        if not row:
            break

        line="%08X: %s  %s\n"%(offset+options.base,
                               " ".join(["%02X"%row[i] if i<len(row) else "  " for i in cols]),
                               "".join([(chr(row[i]) if 32<=row[i]<=126 else ".") if i<len(row) else " " for i in cols]))

        sys.stdout.write(line)

        offset+=options.cols

##########################################################################
##########################################################################

def main(options):
    # file_names=[]
    # for arg in args:
    #     file_names+=glob.glob(arg)

    # if len(file_names)==0:
    #     sys.stderr.write("FATAL: given name(s) don't appear to match any file(s).")
    #     sys.exit(1)

    try:
        if options.file=="-": dump(sys.stdin.buffer,options)
        else:
            with open(options.file,"rb") as f: dump(f,options)
    except IOError as e:
        if e.errno==32:
            # Broken pipe. Just ignore this.
            pass
        else:
            raise

##########################################################################
##########################################################################

# http://stackoverflow.com/questions/25513043/python-argparse-fails-to-parse-hex-formatting-to-int-type
def auto_int(x): return int(x,0)

if __name__=="__main__":
    parser=argparse.ArgumentParser()

    parser.add_argument("-c","--cols",dest="cols",metavar="COLS",default=16,type=int,help="set number of columns to COLS")
    parser.add_argument("-b","--base",default=0,type=auto_int,help="base address for offsets")
    parser.add_argument("file",metavar="FILE",help="file to dump")

    main(parser.parse_args(sys.argv[1:]))
